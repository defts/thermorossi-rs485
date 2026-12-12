#include "stove.h"

#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <iterator>

namespace esphome {
namespace thermorossi_rs485 {

namespace {

// Longer than this between two readings of the auger, the time in between is not counted.
constexpr double AUGER_MAX_STEP = 2.0;

const char *const STATUSES[] = {"off", "off", "starting", "working", "waiting_to_start", "temperature_reached",
                                "no_schedule", "waiting_for_schedule", "alarm", "summer_shutdown"};
constexpr int ALARM_STATUS = 8;

constexpr int SUB_STEP = 0x20;

const char *const ALARMS[] = {"no_pellets",
                              "ignition_failed",
                              "flue_gas_blocked",
                              "maximum_temperature",
                              "flue_gas_probe_disconnected",
                              "exhaust_fan_speed_sensor",
                              "exhaust_fan_fault",
                              "seismic",
                              "probe_s1_disconnected",
                              "probe_s2_disconnected",
                              "domestic_water_probe_disconnected",
                              "sta_probe_disconnected",
                              "cleaning_motor",
                              "ash_drawer_full",
                              "ash_drawer_missing",
                              "display_timeout",
                              "stg_probe_disconnected"};

const char *const DAY_NAMES[] = {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"};
constexpr int WEEK_MINUTES = 7 * 1440;

// Module registers (written by the panel).
constexpr int STATUS = 6, ALARMS_LOW = 8, ALARMS_HIGH = 9, PELLETS = 10;
constexpr int SETPOINT = 15, FLUE_GAS = 21, CLOCK = 22;
// Board registers (read from it, or written by the panel).
constexpr int AUGER = 2, EXHAUST_FAN = 5, BOARD_TEMPERATURE = 10, PHASE = 35;

const char *phase_name(int code) {
  if (code >= 2 * SUB_STEP)
    return nullptr;
  switch (code & ~SUB_STEP) {
    case 0:
    case 2:  // the fire out, the exhaust fan stopped: the fans cool the stove down
      return "off";
    case 12:
    case 13:
    case 15:
      return "igniting";
    case 14:
      return "burning";
    case 4:
    case 6:
      return "shutting_down";
    default:
      return nullptr;
  }
}

std::vector<std::string> alarm_names(uint32_t code) {
  std::vector<std::string> names;
  for (int bit = 0; bit < 32; bit++) {
    if (!(code >> bit & 1))
      continue;
    names.push_back(bit < static_cast<int>(std::size(ALARMS)) ? ALARMS[bit] : "bit_" + std::to_string(bit));
  }
  return names;
}

// Minutes since Monday 00:00 on the stove's clock. The panel sends 0 before its clock.
std::optional<int> clock_minutes(std::optional<uint16_t> value) {
  if (!value || *value == 0)
    return {};
  const int day = *value >> 11, hour = (*value >> 6) & 0x1F, minute = *value & 0x3F;
  if (day > 6 || hour > 23 || minute > 59)
    return {};
  return day * 1440 + hour * 60 + minute;
}

std::string clock_text(int minutes) {
  char text[32];
  std::snprintf(text, sizeof text, "%s %02d:%02d", DAY_NAMES[minutes / 1440], minutes % 1440 / 60, minutes % 60);
  return text;
}

// The stove's clock minus the local time, in minutes, the shortest way round the week.
int offset(int clock, int local) {
  int shifted = (clock - local + WEEK_MINUTES / 2) % WEEK_MINUTES;
  if (shifted < 0)
    shifted += WEEK_MINUTES;
  return shifted - WEEK_MINUTES / 2;
}

// As Python's round(value, 1): on the exact value of the double, ties to even.
double round_tenth(double value) {
  char text[32];
  std::snprintf(text, sizeof text, "%.1f", value);
  return std::strtod(text, nullptr);
}

// The slots in use of each day, once the panel has sent the whole schedule.
std::optional<Week> week(const Registers &module) {
  Week week;
  for (int day = 0; day < 7; day++) {
    for (int slot = 0; slot < 3; slot++) {
      const int reg = SCHEDULE + 6 * day + 2 * slot;
      const std::optional<uint16_t> on = module.get(reg), off = module.get(reg + 1);
      if (!on || !off)
        return {};
      if (*on != *off)
        week[day].push_back({*on, *off});
    }
  }
  return week;
}

}  // namespace

void Registers::update(const Frame &frame) {
  if (!frame.start)
    return;
  for (size_t i = 0; i < frame.values.size(); i++) {
    const size_t reg = *frame.start + i;
    if (reg < this->values_.size()) {
      this->values_[reg] = frame.values[i];
      this->known_.set(reg);
    }
  }
}

std::optional<uint16_t> Registers::get(int reg) const {
  if (reg < 0 || reg >= static_cast<int>(this->values_.size()) || !this->known_.test(reg))
    return {};
  return this->values_[reg];
}

void Stove::observe(const Frame &frame, double now) {
  if (frame.address == MODULE) {
    if (frame.kind == Kind::READ_REQUEST) {
      this->last_poll_ = now;
    } else if (frame.kind == Kind::WRITE_REQUEST) {
      this->module_.update(frame);
    }
  } else if (frame.address == BOARD && (frame.kind == Kind::READ_RESPONSE || frame.kind == Kind::WRITE_REQUEST)) {
    this->board_.update(frame);
    if (frame.start && *frame.start <= AUGER && AUGER < *frame.start + static_cast<int>(frame.values.size()))
      this->count_auger_(now, frame.values[AUGER - *frame.start] & 1);
  }
}

void Stove::count_auger_(double now, bool on) {
  if (this->auger_since_ && this->auger_on_) {
    const double step = now - *this->auger_since_;
    if (step >= 0 && step <= AUGER_MAX_STEP)
      this->auger_run_time_ += step;
  }
  this->auger_since_ = now;
  this->auger_on_ = on;
}

StoveState Stove::state(double now, std::optional<int> local_week_minute) {
  const bool linked = this->last_poll_ && now - *this->last_poll_ <= LINK_TIMEOUT;
  const double auger_run_time = round_tenth(this->auger_run_time_);
  std::optional<int> clock_time;
  const std::optional<uint16_t> clock = this->module_.get(CLOCK);
  if (local_week_minute && clock) {
    if (!this->clock_ || this->clock_->first != *clock)
      this->clock_ = std::make_pair(*clock, *local_week_minute);
    clock_time = this->clock_->second;
  }
  return decode(this->module_, this->board_, linked, auger_run_time, clock_time);
}

StoveState decode(const Registers &panel_module, const Registers &board, bool linked, double auger_run_time,
                  std::optional<int> local_week_minute) {
  const Registers none;
  const Registers &module = linked ? panel_module : none;
  StoveState s;
  if (const auto status = module.get(STATUS)) {
    s.status_code = *status & 0xFF;
    s.stove = *s.status_code >= 2 && *s.status_code <= 5;
    if (*s.status_code < static_cast<int>(std::size(STATUSES)))
      s.status = STATUSES[*s.status_code];
  }
  s.phase_code = board.get(PHASE);
  if (s.phase_code) {
    if (const char *phase = phase_name(*s.phase_code))
      s.phase = phase;
  }
  const auto alarms_low = module.get(ALARMS_LOW), alarms_high = module.get(ALARMS_HIGH);
  if (alarms_low && alarms_high)
    s.alarm_code = static_cast<uint32_t>(*alarms_high) << 16 | *alarms_low;
  if (s.alarm_code || s.status_code)
    s.alarm = s.alarm_code.value_or(0) != 0 || s.status_code == ALARM_STATUS;
  s.alarms = alarm_names(s.alarm_code.value_or(0));
  s.flue_gas_temperature = module.get(FLUE_GAS);
  s.power_level = module.get(POWER);
  s.fan_level = module.get(FAN);
  if (const auto setpoint = module.get(SETPOINT); setpoint && *setpoint)  // 0 means none
    s.setpoint = *setpoint * 0.25 - 18;
  if (const auto pellets = module.get(PELLETS))
    s.pellets_low = *pellets != 0;
  if (const auto flags = module.get(FLAGS))
    s.schedule = (*flags & 1) != 0;
  s.week = week(module);
  s.panel_link = linked;
  if (const std::optional<int> clock = clock_minutes(module.get(CLOCK))) {
    s.stove_clock = clock_text(*clock);
    if (local_week_minute)
      s.clock_offset = offset(*clock, *local_week_minute);
  }
  s.exhaust_fan_speed = board.get(EXHAUST_FAN);
  s.board_temperature = board.get(BOARD_TEMPERATURE);
  if (const auto auger = board.get(AUGER))
    s.auger = (*auger & 1) != 0;
  s.auger_run_time = auger_run_time;
  return s;
}

std::string time_text(uint16_t value) {
  char text[8];
  std::snprintf(text, sizeof text, "%02d:%02d", value >> 8, value & 0xFF);
  return text;
}

std::string alarms_text(const std::vector<std::string> &alarms) {
  if (alarms.empty())
    return "none";
  std::string text;
  for (const std::string &name : alarms) {
    if (!text.empty())
      text += ", ";
    text += name;
  }
  return text;
}

std::string day_text(const std::vector<Slot> &slots) {
  std::string text;
  for (const Slot &slot : slots)
    text += (text.empty() ? "" : " ") + time_text(slot.on) + "-" + time_text(slot.off);
  return text;
}

namespace {

// "07:30" as hour << 8 | minute in `value`; false when it is not a time.
bool parse_time(const std::string &text, uint16_t &value) {
  const size_t colon = text.find(':');
  if (colon == std::string::npos || colon == 0 || colon > 2 || text.size() != colon + 3)
    return false;
  for (size_t i = 0; i < text.size(); i++) {
    if (i != colon && !std::isdigit(static_cast<unsigned char>(text[i])))
      return false;
  }
  const int hour = std::stoi(text.substr(0, colon)), minute = std::stoi(text.substr(colon + 1));
  if (hour > 23 || minute > 59)
    return false;
  value = static_cast<uint16_t>(hour << 8 | minute);
  return true;
}

}  // namespace

const char *parse_day(const std::string &text, std::array<uint16_t, 6> &registers) {
  std::vector<Slot> slots;
  size_t pos = 0;
  while (pos < text.size()) {
    if (std::isspace(static_cast<unsigned char>(text[pos]))) {
      pos++;
      continue;
    }
    size_t end = pos;
    while (end < text.size() && !std::isspace(static_cast<unsigned char>(text[end])))
      end++;
    const std::string word = text.substr(pos, end - pos);
    pos = end;
    const size_t dash = word.find('-');
    Slot slot{0, 0};
    if (dash == std::string::npos || !parse_time(word.substr(0, dash), slot.on) ||
        !parse_time(word.substr(dash + 1), slot.off))
      return "a slot is written 06:30-09:00";
    if (slot.off <= slot.on)
      return "a slot ends after it starts";
    if (slots.size() == SLOTS_A_DAY)
      return "3 slots a day at most";
    if (!slots.empty() && slot.on < slots.back().off)
      return "slots must follow each other";
    slots.push_back(slot);
  }
  registers.fill(0);
  for (size_t i = 0; i < slots.size(); i++) {
    registers[2 * i] = slots[i].on;
    registers[2 * i + 1] = slots[i].off;
  }
  return nullptr;
}

}  // namespace thermorossi_rs485
}  // namespace esphome
