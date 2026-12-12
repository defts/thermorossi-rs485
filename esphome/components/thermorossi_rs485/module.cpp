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

const char *setting_refusal(const Setting &setting, int value, const StoveState &state) {
  if (!state.panel_link)
    return "the panel does not poll the module";
  if (!state.power_level)
    return "the stove's power level is not known yet";
  if (*state.power_level == 0)
    return "the stove is off: the panel would get power level 0 back";
  if (value < setting.lowest || value > setting.highest)
    return "the value is out of range";
  return nullptr;
}

Module::Module() { this->reset_(); }

void Module::reset_() {
  this->registers_.fill(0);
  this->registers_[COUNTER] = COUNTER_BASE;
  this->registers_[FLAGS] = FRESH_FLAGS;
  this->known_.reset();
  this->settings_.fill(std::nullopt);
  this->settings_read_ = false;
  this->delivered_.reset();
  this->first_heard_.reset();
  this->asked_.reset();
}

void Module::send(Command command) {
  this->settings_.fill(std::nullopt);
  this->post_(static_cast<uint16_t>(command));
  this->log_(command == Command::ON ? "command on in the mailbox" : "command off in the mailbox");
}

const char *Module::change(const Setting &setting, uint16_t value) {
  // The panel reads all of registers 7-15: it must get its own back but for the one that changes.
  for (int reg = SETTINGS_FIRST; reg < SETTINGS_FIRST + SETTINGS_COUNT; reg++) {
    if (!this->known_[reg])
      return "the panel has not sent its settings yet";
  }
  const uint16_t mailbox = this->registers_[MAILBOX];
  if (mailbox != 0 && mailbox != SETTINGS_COMMAND)
    return "on or off still waits for the panel";
  if (mailbox != SETTINGS_COMMAND)
    this->settings_.fill(std::nullopt);
  this->settings_[setting.reg - SETTINGS_FIRST] = value;
  this->post_(SETTINGS_COMMAND);
  char message[64];
  std::snprintf(message, sizeof message, "%s %u in the mailbox", setting.name, static_cast<unsigned>(value));
  this->log_(message);
  return nullptr;
}

void Module::post_(uint16_t command) {
  this->registers_[COUNTER] = COUNTER_BASE | ((this->registers_[COUNTER] + 1) & 0x7FFF);
  this->registers_[MAILBOX] = command;
  this->settings_read_ = false;
  this->delivered_.reset();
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
  if (!this->first_heard_)
    this->first_heard_ = now;
  this->expire_(now);
  if (frame.function == READ_HOLDING) {
    this->ask_(now);
    return this->read_(*frame.start, frame.count, now);
  }
  if (frame.function == WRITE_MULTIPLE || frame.function == WRITE_SINGLE) {
    this->write_(*frame.start, frame.values);
    if (frame.function == WRITE_SINGLE)
      return frame.raw;
    return write_response(MODULE, *frame.start, frame.count);
  }
  return {};
}

void Module::ask_(double now) {
  bool schedule_known = true;
  for (int reg = SCHEDULE; reg < SCHEDULE + SCHEDULE_COUNT; reg++)
    schedule_known = schedule_known && this->known_[reg];
  if (schedule_known || !this->first_heard_ || now - *this->first_heard_ < ASK_AFTER)
    return;
  if (this->asked_ && now - *this->asked_ < ASK_AGAIN)
    return;
  this->asked_ = now;
  this->registers_[COUNTER] = 0;
  this->log_("asking the panel for its schedule");
}

std::vector<uint8_t> Module::read_(int start, int count, double now) {
  std::vector<uint16_t> values;
  for (int reg = start; reg < start + count; reg++)
    values.push_back(reg < REGISTERS ? this->registers_[reg] : 0);
  bool waiting = false;
  for (const auto &value : this->settings_)
    waiting = waiting || value.has_value();
  if (waiting && start <= SETTINGS_FIRST && SETTINGS_FIRST + SETTINGS_COUNT <= start + count) {
    for (int i = 0; i < SETTINGS_COUNT; i++) {
      if (this->settings_[i])
        values[SETTINGS_FIRST + i - start] = *this->settings_[i];
    }
    this->settings_read_ = true;
  }
  if (start <= MAILBOX && MAILBOX < start + count && values[MAILBOX - start] && !this->delivered_)
    this->delivered_ = now;
  return read_response(MODULE, values);
}

void Module::write_(int start, const std::vector<uint16_t> &values) {
  for (size_t i = 0; i < values.size(); i++) {
    const int reg = start + static_cast<int>(i);
    if (reg == MAILBOX) {
      // Only a 0 after the panel read the command means something: it took it. The panel also
      // pushes register 1 with its state, which must not wipe a command; nor settings it has not
      // read yet.
      if (values[i] == 0 && this->delivered_ && this->taken_()) {
        this->log_("command taken by the panel");
        this->clear_();
      }
    } else if (reg < REGISTERS) {
      this->registers_[reg] = values[i];
      this->known_[reg] = true;
    }
  }
}

bool Module::taken_() const { return this->registers_[MAILBOX] != SETTINGS_COMMAND || this->settings_read_; }

void Module::expire_(double now) {
  if (this->registers_[MAILBOX] && this->delivered_ && now - *this->delivered_ >= COMMAND_TTL) {
    this->log_("command not taken by the panel: cleared");
    this->clear_();
  }
}

void Module::clear_() {
  this->registers_[MAILBOX] = 0;
  this->settings_.fill(std::nullopt);
  this->settings_read_ = false;
  this->delivered_.reset();
}

void Module::log_(const char *message) const {
  if (this->logger_ != nullptr)
    this->logger_(message);
}

}  // namespace thermorossi_rs485
}  // namespace esphome
