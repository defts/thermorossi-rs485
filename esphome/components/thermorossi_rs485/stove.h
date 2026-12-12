// The stove's state, rebuilt from what the panel says on the bus. Mirrors
// src/thermorossi_rs485/stove.py; the register map is in docs/protocol.md.
#pragma once

#include <array>
#include <bitset>
#include <cstdint>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "modbus.h"

namespace esphome {
namespace thermorossi_rs485 {

constexpr uint8_t MODULE = 66;
constexpr uint8_t BOARD = 55;

// Module registers the module answers too: the flags (bit 0: the schedule on), the power and fan
// levels, and the schedule, 6 registers a day from Monday.
constexpr int FLAGS = 7, POWER = 12, FAN = 13, SCHEDULE = 24, SCHEDULE_COUNT = 42;
constexpr int SLOTS_A_DAY = 3;
inline constexpr const char *DAYS[] = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"};

// A module the panel has not polled for this long is no longer adopted.
constexpr double LINK_TIMEOUT = 10.0;

struct Slot {
  uint16_t on;   // hour << 8 | minute
  uint16_t off;
  bool operator==(const Slot &other) const { return this->on == other.on && this->off == other.off; }
};

// The slots in use of each day, from Monday.
using Week = std::array<std::vector<Slot>, 7>;

// What the stove is doing; empty: not known yet. Field names are the entity keys of
// docs/home-assistant.md, as in Python's StoveState.
struct StoveState {
  std::optional<bool> stove;
  std::optional<std::string> status;
  std::optional<int> status_code;
  std::optional<std::string> phase;
  std::optional<int> phase_code;
  std::optional<int> flue_gas_temperature;
  std::optional<int> power_level;
  std::optional<int> fan_level;
  std::optional<double> setpoint;
  std::optional<bool> alarm;
  std::vector<std::string> alarms;
  std::optional<uint32_t> alarm_code;
  std::optional<bool> pellets_low;
  std::optional<bool> schedule;
  std::optional<Week> week;
  bool panel_link{false};
  std::optional<std::string> stove_clock;
  std::optional<int> clock_offset;
  std::optional<int> exhaust_fan_speed;
  std::optional<int> board_temperature;
  std::optional<bool> auger;
  double auger_run_time{0.0};
};

// The registers frames carried, by number. Only 0-255 are kept: nothing decoded lives above.
class Registers {
 public:
  void update(const Frame &frame);
  std::optional<uint16_t> get(int reg) const;

 protected:
  std::array<uint16_t, 256> values_{};
  std::bitset<256> known_;
};

// Listens to the bus and keeps what the panel said.
class Stove {
 public:
  // Takes in one frame heard on the bus at `now` (seconds, monotonic).
  void observe(const Frame &frame, double now);
  // The state at `now`. With the local time (minutes since Monday 00:00), the clock offset too:
  // against the local time of the first call that saw the stove's clock at its current value, as
  // the panel writes it when its minute turns.
  StoveState state(double now, std::optional<int> local_week_minute);

 protected:
  void count_auger_(double now, bool on);

  Registers module_;
  Registers board_;
  std::optional<double> last_poll_;
  std::optional<double> auger_since_;
  bool auger_on_{false};
  double auger_run_time_{0.0};
  std::optional<std::pair<uint16_t, int>> clock_;  // the clock register, and the local time it was first seen
};

// The meaning of the module's and the board's registers. What the module holds is the panel's
// word only while the panel polls it: unknown otherwise.
StoveState decode(const Registers &module, const Registers &board, bool linked, double auger_run_time,
                  std::optional<int> local_week_minute);

// "06:30" for a schedule register.
std::string time_text(uint16_t value);
// "none", or the names joined by ", ".
std::string alarms_text(const std::vector<std::string> &alarms);
// "06:30-09:00 17:30-22:00": a day's slots in use, empty for none.
std::string day_text(const std::vector<Slot> &slots);
// A day's 6 schedule registers for slots written as day_text writes them. Returns why they
// cannot be, nullptr when they can.
const char *parse_day(const std::string &text, std::array<uint16_t, 6> &registers);

}  // namespace thermorossi_rs485
}  // namespace esphome
