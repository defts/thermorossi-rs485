#include "thermorossi_rs485.h"

#include <algorithm>
#include <cmath>

#include "esphome/core/hal.h"
#include "esphome/core/log.h"

#include "stove_switch.h"

namespace esphome {
namespace thermorossi_rs485 {

static const char *const TAG = "thermorossi_rs485";

// Modbus wants 3.5 characters of silence before an answer: about 1 ms at 38400 baud.
static const uint32_t ANSWER_DELAY_US = 2000;
// How often the state is published when the bus brings nothing new: the panel link and the clock
// offset change with time alone.
static const uint64_t PUBLISH_INTERVAL_MS = 1000;
// Home Assistant takes no state longer than this.
static const size_t MAX_STATE_LENGTH = 255;

namespace {

// A frame's first bytes in hex, for a log line.
struct Hex {
  explicit Hex(const std::vector<uint8_t> &data) { format_hex_pretty_to(this->text, data.data(), data.size(), ' '); }
  char text[format_hex_pretty_size(16)];
};

// Everything the first time, then what changed.
template<typename T> bool due(const std::optional<T> &value, const std::optional<T> &old, bool all) {
  return all ? value.has_value() : value != old;
}

template<typename T>
void publish(sensor::Sensor *sensor, const std::optional<T> &value, const std::optional<T> &old, bool all) {
  if (sensor != nullptr && due(value, old, all))
    sensor->publish_state(value ? static_cast<float>(*value) : NAN);
}

// A level: 0, the stove off, is outside the number's range and shows as unknown.
void publish(number::Number *number, const std::optional<int> &value, const std::optional<int> &old, bool all) {
  if (number != nullptr && due(value, old, all))
    number->publish_state(value && *value > 0 ? static_cast<float>(*value) : NAN);
}

void publish(binary_sensor::BinarySensor *sensor, const std::optional<bool> &value, const std::optional<bool> &old,
             bool all) {
  if (sensor == nullptr || !due(value, old, all))
    return;
  if (value) {
    sensor->publish_state(*value);
  } else {
    sensor->invalidate_state();
  }
}

void publish(text_sensor::TextSensor *sensor, const std::optional<std::string> &value,
             const std::optional<std::string> &old, bool all) {
  if (sensor != nullptr && due(value, old, all))
    sensor->publish_state(value ? value->substr(0, MAX_STATE_LENGTH) : "unknown");
}

std::optional<std::string> alarms(const StoveState &state) {
  if (!state.alarm_code)
    return {};
  return alarms_text(state.alarms);
}

std::optional<std::string> day(const StoveState &state, int day) {
  if (!state.week)
    return {};
  return day_text((*state.week)[day]);
}

}  // namespace

void ThermorossiRS485::setup() {
  this->module_.set_logger([](const char *message) { ESP_LOGI(TAG, "Module: %s", message); });
  // Measure the answer latency on the bench before trading this for waking on the UART.
  this->high_frequency_.start();
}

void ThermorossiRS485::dump_config() {
  ESP_LOGCONFIG(TAG, "Thermorossi RS-485: the stove's Wi-Fi module, at address %u", MODULE);
#ifdef USE_TIME
  if (this->time_ != nullptr) {
    ESP_LOGCONFIG(TAG, "  Clock offset: against the time component");
    return;
  }
#endif
  ESP_LOGCONFIG(TAG, "  Clock offset: unknown, no time_id");
}

void ThermorossiRS485::loop() {
  const uint64_t now_ms = millis_64();
  const double now = now_ms / 1000.0;
  bool heard_frames = false;
  const size_t available = this->available();
  if (available > 0) {
    uint8_t data[256];
    const size_t length = std::min(available, sizeof data);
    if (this->read_array(data, length)) {
      this->heard_ = true;
      this->last_byte_ms_ = now_ms;
      this->last_byte_us_ = micros();
      const std::vector<Frame> frames = this->parser_.feed(data, length);
      const bool more = this->parser_.buffered() > 0 || this->available() > 0;
      for (size_t i = 0; i < frames.size(); i++) {
        // Anything heard after a request means the panel did not wait: answering now would talk
        // over it.
        const bool late = i + 1 < frames.size() || more;
        this->handle_(frames[i], now, late);
      }
      heard_frames = !frames.empty();
    }
  } else if (this->heard_ && now_ms - this->last_byte_ms_ > GAP_MS) {
    this->heard_ = false;
    this->parser_.gap();
    if (this->parser_.dropped() != this->dropped_) {
      ESP_LOGD(TAG, "%u bytes heard made no frame", static_cast<unsigned>(this->parser_.dropped() - this->dropped_));
      this->dropped_ = this->parser_.dropped();
    }
  }
  if (heard_frames || now_ms - this->last_publish_ms_ >= PUBLISH_INTERVAL_MS) {
    this->last_publish_ms_ = now_ms;
    this->publish_(now);
  }
}

void ThermorossiRS485::handle_(const Frame &frame, double now, bool late) {
  this->stove_.observe(frame, now);
  if (late) {
    if (frame.address == MODULE)
      ESP_LOGW(TAG, "Too late to answer %s: the bus has moved on", Hex(frame.raw).text);
    return;
  }
  const std::optional<std::vector<uint8_t>> answer = this->module_.answer(frame, now);
  if (!answer)
    return;
  const uint32_t quiet = micros() - this->last_byte_us_;
  if (quiet < ANSWER_DELAY_US)
    delayMicroseconds(ANSWER_DELAY_US - quiet);
  this->write_array(*answer);
  ESP_LOGV(TAG, "Answered %s with %s", Hex(frame.raw).text, Hex(*answer).text);
}

void ThermorossiRS485::command(bool on) {
  const Command command = on ? Command::ON : Command::OFF;
  if (const char *reason = refusal(command, this->stove_.state(millis_64() / 1000.0, std::nullopt))) {
    ESP_LOGW(TAG, "Turning the stove %s refused: %s", on ? "on" : "off", reason);
    return;
  }
  this->module_.send(command);
}

void ThermorossiRS485::change(const Setting &setting, float value) {
  const long level = std::lround(value);
  if (std::fabs(value - static_cast<float>(level)) > 0.001f) {
    ESP_LOGW(TAG, "Setting the %s to %.2f refused: not a whole number", setting.name, value);
    return;
  }
  const StoveState state = this->stove_.state(millis_64() / 1000.0, std::nullopt);
  const char *reason = setting_refusal(setting, static_cast<int>(level), state);
  if (reason == nullptr)
    reason = this->module_.change(setting, static_cast<uint16_t>(level));
  if (reason != nullptr)
    ESP_LOGW(TAG, "Setting the %s to %ld refused: %s", setting.name, level, reason);
}

void ThermorossiRS485::switch_schedule(bool on) {
  const char *reason = schedule_refusal(this->stove_.state(millis_64() / 1000.0, std::nullopt));
  if (reason == nullptr)
    reason = this->module_.switch_schedule(on);
  if (reason != nullptr)
    ESP_LOGW(TAG, "Turning the schedule %s refused: %s", on ? "on" : "off", reason);
}

void ThermorossiRS485::set_day(int day, const std::string &slots) {
  std::array<uint16_t, 6> registers{};
  const char *reason = parse_day(slots, registers);
  if (reason == nullptr)
    reason = schedule_refusal(this->stove_.state(millis_64() / 1000.0, std::nullopt));
  if (reason == nullptr)
    reason = this->module_.set_day(day, registers);
  if (reason != nullptr)
    ESP_LOGW(TAG, "%s's slots '%s' refused: %s", DAYS[day], slots.c_str(), reason);
}

void ThermorossiRS485::publish_(double now) {
  const StoveState state = this->stove_.state(now, this->local_week_minute_());
  const StoveState &old = this->published_;
  const bool all = !this->published_once_;
  if (this->stove_switch_ != nullptr && state.stove && due(state.stove, old.stove, all))
    this->stove_switch_->publish_state(*state.stove);
  publish(this->status_text_sensor_, state.status, old.status, all);
  publish(this->phase_text_sensor_, state.phase, old.phase, all);
  publish(this->flue_gas_temperature_sensor_, state.flue_gas_temperature, old.flue_gas_temperature, all);
  publish(this->power_level_number_, state.power_level, old.power_level, all);
  publish(this->fan_level_number_, state.fan_level, old.fan_level, all);
  publish(this->setpoint_sensor_, state.setpoint, old.setpoint, all);
  publish(this->alarm_binary_sensor_, state.alarm, old.alarm, all);
  publish(this->alarms_text_sensor_, alarms(state), alarms(old), all);
  publish(this->pellets_low_binary_sensor_, state.pellets_low, old.pellets_low, all);
  if (this->schedule_switch_ != nullptr && state.schedule && due(state.schedule, old.schedule, all))
    this->schedule_switch_->publish_state(*state.schedule);
  for (int d = 0; d < 7; d++) {
    // A text has no unknown: nothing until the panel sends its schedule.
    const std::optional<std::string> slots = day(state, d);
    if (this->days_[d] != nullptr && slots && due(slots, day(old, d), all))
      this->days_[d]->publish_state(*slots);
  }
  publish(this->panel_link_binary_sensor_, std::optional<bool>(state.panel_link), std::optional<bool>(old.panel_link),
          all);
  publish(this->stove_clock_text_sensor_, state.stove_clock, old.stove_clock, all);
  publish(this->clock_offset_sensor_, state.clock_offset, old.clock_offset, all);
  publish(this->exhaust_fan_speed_sensor_, state.exhaust_fan_speed, old.exhaust_fan_speed, all);
  publish(this->board_temperature_sensor_, state.board_temperature, old.board_temperature, all);
  publish(this->auger_binary_sensor_, state.auger, old.auger, all);
  publish(this->auger_run_time_sensor_, std::optional<double>(state.auger_run_time),
          std::optional<double>(old.auger_run_time), all);
  this->published_ = state;
  this->published_once_ = true;
}

// Minutes since Monday 00:00, local time; empty without a time component or before it is set.
std::optional<int> ThermorossiRS485::local_week_minute_() {
#ifdef USE_TIME
  if (this->time_ != nullptr) {
    const ESPTime time = this->time_->now();
    if (time.is_valid())
      return (time.day_of_week + 5) % 7 * 1440 + time.hour * 60 + time.minute;  // Sunday is 1
  }
#endif
  return {};
}

}  // namespace thermorossi_rs485
}  // namespace esphome
