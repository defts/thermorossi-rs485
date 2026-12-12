#pragma once

#include <array>
#include <optional>
#include <string>

#include "esphome/components/binary_sensor/binary_sensor.h"
#include "esphome/components/number/number.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/text/text.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/components/uart/uart.h"
#include "esphome/core/component.h"
#include "esphome/core/defines.h"
#include "esphome/core/helpers.h"
#ifdef USE_TIME
#include "esphome/components/time/real_time_clock.h"
#endif

#include "modbus.h"
#include "module.h"
#include "stove.h"

namespace esphome {
namespace thermorossi_rs485 {

class StoveSwitch;
class ScheduleSwitch;

// Answers the stove's panel as its Wi-Fi module (slave 66), listens to the panel and the power
// board, and publishes the stove's state.
class ThermorossiRS485 : public Component, public uart::UARTDevice {
  SUB_SENSOR(flue_gas_temperature)
  SUB_SENSOR(setpoint)
  SUB_SENSOR(clock_offset)
  SUB_SENSOR(exhaust_fan_speed)
  SUB_SENSOR(board_temperature)
  SUB_SENSOR(auger_run_time)
  SUB_BINARY_SENSOR(alarm)
  SUB_BINARY_SENSOR(pellets_low)
  SUB_BINARY_SENSOR(panel_link)
  SUB_BINARY_SENSOR(auger)
  SUB_TEXT_SENSOR(status)
  SUB_TEXT_SENSOR(phase)
  SUB_TEXT_SENSOR(stove_clock)
  SUB_TEXT_SENSOR(alarms)
  SUB_NUMBER(power_level)
  SUB_NUMBER(fan_level)

 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  // Before Wi-Fi: the panel adopts a module only in the 27 s after its power-on.
  float get_setup_priority() const override { return setup_priority::DATA; }

  void set_stove_switch(StoveSwitch *stove_switch) { this->stove_switch_ = stove_switch; }
  void set_schedule_switch(ScheduleSwitch *schedule_switch) { this->schedule_switch_ = schedule_switch; }
  // The text of a schedule day, 0 for Monday.
  void set_day_text(int day, text::Text *text) { this->days_[day] = text; }
#ifdef USE_TIME
  void set_time(time::RealTimeClock *time) { this->time_ = time; }
#endif
  // Turns the stove on or off through the module's mailbox, unless its state forbids it.
  void command(bool on);
  // Asks the panel to take `value` for `setting`, unless the stove's state forbids it.
  void change(const Setting &setting, float value);
  // Turns the panel's weekly schedule on or off, unless the stove's state forbids it.
  void switch_schedule(bool on);
  // Asks the panel to take a day's slots, written as "06:30-09:00 17:30-22:00".
  void set_day(int day, const std::string &slots);

 protected:
  // A late frame is only listened to: the module is not asked.
  void handle_(const Frame &frame, double now, bool late);
  void publish_(double now);
  std::optional<int> local_week_minute_();

  FrameParser parser_;
  Stove stove_;
  Module module_;
  StoveState published_;
  bool published_once_{false};
  StoveSwitch *stove_switch_{nullptr};
  ScheduleSwitch *schedule_switch_{nullptr};
  std::array<text::Text *, 7> days_{};
#ifdef USE_TIME
  time::RealTimeClock *time_{nullptr};
#endif
  HighFrequencyLoopRequester high_frequency_;
  bool heard_{false};  // bytes heard since the last silence
  uint64_t last_byte_ms_{0};
  uint32_t last_byte_us_{0};
  uint64_t last_publish_ms_{0};
  size_t dropped_{0};
};

}  // namespace thermorossi_rs485
}  // namespace esphome
