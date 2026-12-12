// The Wi-Fi module the panel looks for at address 66: its registers, and its command mailbox.
// The rules of the mailbox are in docs/home-assistant.md#commands. Mirrors
// src/thermorossi_rs485/module.py.
#pragma once

#include <array>
#include <bitset>
#include <cstdint>
#include <map>
#include <optional>
#include <vector>

#include "modbus.h"
#include "stove.h"

namespace esphome {
namespace thermorossi_rs485 {

enum class Command : uint16_t { ON = 0x5A00, OFF = 0xA500 };

// The commands that make the panel read the module's registers and take what is in them: the
// settings (registers 7-15: the flags, the power and fan levels, the setpoint), and the schedule.
constexpr uint16_t SETTINGS_COMMAND = 0x0001, SCHEDULE_COMMAND = 0x0002;
constexpr int SETTINGS_FIRST = 7, SETTINGS_COUNT = 9;
constexpr uint16_t SCHEDULE_ON = 1;  // bit 0 of the flags

// A command the panel read but did not clear is cleared this long after. The stove off, the panel
// has taken up to 7 s to read the registers of a command.
constexpr double COMMAND_TTL = 15.0;

// Polled this long without the schedule, the module asks the panel for all its registers.
constexpr double ASK_AFTER = 5.0;
constexpr double ASK_AGAIN = 60.0;

// A setting the panel takes from the module: its register, its lowest and highest value.
struct Setting {
  const char *name;
  int reg;
  int lowest;
  int highest;
};
inline constexpr Setting POWER_LEVEL{"power level", POWER, 1, 5};
inline constexpr Setting FAN_LEVEL{"fan level", FAN, 1, 6};

// Why `command` must not be sent in `state`; nullptr when it can be.
const char *refusal(Command command, const StoveState &state);
// Why `setting` must not be changed to `value` in `state`; nullptr when it can be.
const char *setting_refusal(const Setting &setting, int value, const StoveState &state);
// Why the schedule must not be changed, or turned on or off, in `state`; nullptr when it can be.
const char *schedule_refusal(const StoveState &state);

class Module {
 public:
  using Logger = void (*)(const char *message);

  Module();
  // Puts `command` in the mailbox, in place of one still waiting.
  void send(Command command);
  // Asks the panel to take `value` for `setting`, with any other setting still waiting. Returns why
  // the module did not, nullptr when it did.
  const char *change(const Setting &setting, uint16_t value);
  // Asks the panel to turn its weekly schedule on or off. Returns why the module did not, nullptr
  // when it did.
  const char *switch_schedule(bool on);
  // Asks the panel to take `registers`, the 6 of a schedule day (0: Monday), with any other day
  // still waiting. Returns why the module did not, nullptr when it did.
  const char *set_day(int day, const std::array<uint16_t, 6> &registers);
  // What the module answers to `frame`, heard at `now` (seconds); empty when it stays silent.
  std::optional<std::vector<uint8_t>> answer(const Frame &frame, double now);
  // Where the module tells what becomes of a command.
  void set_logger(Logger logger) { this->logger_ = logger; }

 protected:
  // As fresh as at power-on: what the panel adopts, and an empty mailbox.
  void reset_();
  const char *post_settings_(const std::map<int, uint16_t> &changes);
  void post_(uint16_t command);
  // Without the schedule, puts 0 in register 0: the panel then writes all its registers again,
  // register 0 back to 0x8000 with them.
  void ask_(double now);
  bool knows_(int first, int count) const;
  std::vector<uint8_t> read_(int start, int count, double now);
  void write_(int start, const std::vector<uint16_t> &values);
  bool taken_() const;
  void expire_(double now);
  void clear_();
  void log_(const char *message) const;

  std::array<uint16_t, 256> registers_{};
  std::bitset<256> known_;  // the registers the panel wrote since the module started afresh
  // What the module answers in place of the panel's own registers, while the command that makes
  // the panel read them waits; and whether the panel has read them.
  std::map<int, uint16_t> pending_;
  bool pending_read_{false};
  std::optional<double> delivered_;    // when the panel first read the command in the mailbox
  std::optional<double> last_heard_;   // the panel's last request to the module
  std::optional<double> first_heard_;  // its first since the module started afresh
  std::optional<double> asked_;        // when the module last asked for the schedule
  Logger logger_{nullptr};
};

}  // namespace thermorossi_rs485
}  // namespace esphome
