#include "module.h"

#include <cstdio>

namespace esphome {
namespace thermorossi_rs485 {

namespace {

constexpr int REGISTERS = 256;
constexpr int COUNTER = 0, MAILBOX = 1, FLAGS = 3;
constexpr uint16_t COUNTER_BASE = 0x8000;
// What a fresh official module answers: enough for the panel to adopt it.
constexpr uint16_t FRESH_FLAGS = 0x2006;
// A command the panel read but did not clear is cleared this long after.
constexpr double COMMAND_TTL = 5.0;

}  // namespace

const char *refusal(Command command, const StoveState &state) {
  if (!state.panel_link)
    return "the panel does not poll the module";
  if (command == Command::ON && state.phase == "shutting_down")
    return "the fire is shutting down";
  return nullptr;
}

Module::Module() { this->reset_(); }

void Module::reset_() {
  this->registers_.fill(0);
  this->registers_[COUNTER] = COUNTER_BASE;
  this->registers_[FLAGS] = FRESH_FLAGS;
  this->delivered_.reset();
}

void Module::send(Command command) {
  this->registers_[COUNTER] = COUNTER_BASE | ((this->registers_[COUNTER] + 1) & 0x7FFF);
  this->registers_[MAILBOX] = static_cast<uint16_t>(command);
  this->delivered_.reset();
  this->log_(command == Command::ON ? "command on in the mailbox" : "command off in the mailbox");
}

std::optional<std::vector<uint8_t>> Module::answer(const Frame &frame, double now) {
  if (frame.address != MODULE || (frame.kind != Kind::READ_REQUEST && frame.kind != Kind::WRITE_REQUEST) ||
      !frame.start)
    return {};
  if (this->last_heard_ && now - *this->last_heard_ > LINK_TIMEOUT) {
    char message[64];
    std::snprintf(message, sizeof message, "the panel is back after %.0f s: the module starts afresh",
                  now - *this->last_heard_);
    this->log_(message);
    this->reset_();
  }
  this->last_heard_ = now;
  this->expire_(now);
  if (frame.function == READ_HOLDING)
    return this->read_(*frame.start, frame.count, now);
  if (frame.function == WRITE_MULTIPLE || frame.function == WRITE_SINGLE) {
    this->write_(*frame.start, frame.values);
    if (frame.function == WRITE_SINGLE)
      return frame.raw;
    return write_response(MODULE, *frame.start, frame.count);
  }
  return {};
}

std::vector<uint8_t> Module::read_(int start, int count, double now) {
  std::vector<uint16_t> values;
  for (int reg = start; reg < start + count; reg++)
    values.push_back(reg < REGISTERS ? this->registers_[reg] : 0);
  if (start <= MAILBOX && MAILBOX < start + count && values[MAILBOX - start] && !this->delivered_)
    this->delivered_ = now;
  return read_response(MODULE, values);
}

void Module::write_(int start, const std::vector<uint16_t> &values) {
  for (size_t i = 0; i < values.size(); i++) {
    const int reg = start + static_cast<int>(i);
    if (reg == MAILBOX) {
      // Only a 0 after the panel read the command means something: it took it. The panel also
      // pushes register 1 with its state, which must not wipe a command.
      if (values[i] == 0 && this->delivered_) {
        this->log_("command taken by the panel");
        this->registers_[MAILBOX] = 0;
        this->delivered_.reset();
      }
    } else if (reg < REGISTERS) {
      this->registers_[reg] = values[i];
    }
  }
}

void Module::expire_(double now) {
  if (this->registers_[MAILBOX] && this->delivered_ && now - *this->delivered_ >= COMMAND_TTL) {
    this->log_("command not taken by the panel: cleared");
    this->registers_[MAILBOX] = 0;
    this->delivered_.reset();
  }
}

void Module::log_(const char *message) const {
  if (this->logger_ != nullptr)
    this->logger_(message);
}

}  // namespace thermorossi_rs485
}  // namespace esphome
