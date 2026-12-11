// The Wi-Fi module the panel looks for at address 66: its registers, and its command mailbox.
// The rules of the mailbox are in docs/home-assistant.md#commands. Mirrors
// src/thermorossi_rs485/module.py.
#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <vector>

#include "modbus.h"
#include "stove.h"

namespace esphome {
namespace thermorossi_rs485 {

enum class Command : uint16_t { ON = 0x5A00, OFF = 0xA500 };

// Why `command` must not be sent in `state`; nullptr when it can be.
const char *refusal(Command command, const StoveState &state);

class Module {
 public:
  using Logger = void (*)(const char *message);

  Module();
  // Puts `command` in the mailbox, in place of one still waiting.
  void send(Command command);
  // What the module answers to `frame`, heard at `now` (seconds); empty when it stays silent.
  std::optional<std::vector<uint8_t>> answer(const Frame &frame, double now);
  // Where the module tells what becomes of a command.
  void set_logger(Logger logger) { this->logger_ = logger; }

 protected:
  // As fresh as at power-on: what the panel adopts, and an empty mailbox.
  void reset_();
  std::vector<uint8_t> read_(int start, int count, double now);
  void write_(int start, const std::vector<uint16_t> &values);
  void expire_(double now);
  void log_(const char *message) const;

  std::array<uint16_t, 256> registers_{};
  std::optional<double> delivered_;   // when the panel first read the command in the mailbox
  std::optional<double> last_heard_;  // the panel's last request to the module
  Logger logger_{nullptr};
};

}  // namespace thermorossi_rs485
}  // namespace esphome
