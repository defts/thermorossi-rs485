#include "module.h"

#include <cstdio>

namespace esphome {
namespace thermorossi_rs485 {

namespace {

constexpr int REGISTERS = 256;
constexpr int COUNTER = 0, MAILBOX = 1, MODEL = 3;
constexpr uint16_t COUNTER_BASE = 0x8000;
// What a fresh official module answers: enough for the panel to adopt it.
constexpr uint16_t FRESH_FLAGS = 0x2006;
// A command the panel read but did not clear is cleared this long after.
constexpr double COMMAND_TTL = 5.0;

// The registers the panel reads after `command`: the first, and how many; {0, 0} for none.
std::pair<int, int> reads(uint16_t command) {
  if (command == SETTINGS_COMMAND)
    return {SETTINGS_FIRST, SETTINGS_COUNT};
  if (command == SCHEDULE_COMMAND)
    return {SCHEDULE, SCHEDULE_COUNT};
  return {0, 0};
}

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
    return "the stove is off: what the panel does with a level then is not known";
  if (value < setting.lowest || value > setting.highest)
    return "the value is out of range";
  return nullptr;
}

const char *schedule_refusal(const StoveState &state) {
  if (!state.panel_link)
    return "the panel does not poll the module";
  return nullptr;
}

Module::Module() { this->reset_(); }

void Module::reset_() {
  this->registers_.fill(0);
  this->registers_[COUNTER] = COUNTER_BASE;
  this->registers_[MODEL] = FRESH_FLAGS;
  this->known_.reset();
  this->pending_.clear();
  this->pending_read_ = false;
  this->power_.reset();
  this->delivered_.reset();
  this->first_heard_.reset();
  this->asked_.reset();
}

void Module::send(Command command) {
  this->pending_.clear();
  this->post_(static_cast<uint16_t>(command));
  this->log_(command == Command::ON ? "command on in the mailbox" : "command off in the mailbox");
}

const char *Module::change(const Setting &setting, uint16_t value) {
  const char *reason = this->post_settings_({{setting.reg, value}});
  if (reason == nullptr) {
    char message[64];
    std::snprintf(message, sizeof message, "%s %u in the mailbox", setting.name, static_cast<unsigned>(value));
    this->log_(message);
  }
  return reason;
}

const char *Module::switch_schedule(bool on) {
  uint16_t flags = this->registers_[FLAGS];
  if (this->registers_[MAILBOX] == SETTINGS_COMMAND && this->pending_.count(FLAGS))
    flags = this->pending_[FLAGS];
  flags = on ? flags | SCHEDULE_ON : flags & ~SCHEDULE_ON;
  const char *reason = this->post_settings_({{FLAGS, flags}});
  if (reason == nullptr)
    this->log_(on ? "schedule on in the mailbox" : "schedule off in the mailbox");
  return reason;
}

const char *Module::post_settings_(const std::map<int, uint16_t> &changes) {
  // The panel reads all of registers 7-15: it must get its own back but for the ones that change.
  if (!this->knows_(SETTINGS_FIRST, SETTINGS_COUNT))
    return "the panel has not sent its settings yet";
  const uint16_t mailbox = this->registers_[MAILBOX];
  if (mailbox != 0 && mailbox != SETTINGS_COMMAND)
    return "another command still waits for the panel";
  std::map<int, uint16_t> pending = mailbox == SETTINGS_COMMAND ? this->pending_ : std::map<int, uint16_t>{};
  for (const auto &[reg, value] : changes)
    pending[reg] = value;
  if (this->registers_[POWER] == 0 && !pending.count(POWER)) {
    // Off, the panel says power 0: it gets back the level it last burnt at.
    if (!this->power_)
      return "the panel's power level is not known yet: it tells it once the stove burns";
    pending[POWER] = *this->power_;
  }
  this->pending_ = pending;
  this->post_(SETTINGS_COMMAND);
  return nullptr;
}

const char *Module::set_day(int day, const std::array<uint16_t, 6> &registers) {
  // The panel reads the whole week: it must get its own days back.
  if (!this->knows_(SCHEDULE, SCHEDULE_COUNT))
    return "the panel has not sent its schedule yet";
  const uint16_t mailbox = this->registers_[MAILBOX];
  if (mailbox != 0 && mailbox != SCHEDULE_COMMAND)
    return "another command still waits for the panel";
  if (mailbox != SCHEDULE_COMMAND)
    this->pending_.clear();
  for (int i = 0; i < 6; i++)
    this->pending_[SCHEDULE + 6 * day + i] = registers[i];
  this->post_(SCHEDULE_COMMAND);
  char message[64];
  std::snprintf(message, sizeof message, "%s's slots in the mailbox", DAYS[day]);
  this->log_(message);
  return nullptr;
}

void Module::post_(uint16_t command) {
  this->registers_[COUNTER] = COUNTER_BASE | ((this->registers_[COUNTER] + 1) & 0x7FFF);
  this->registers_[MAILBOX] = command;
  this->pending_read_ = false;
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
  if (this->knows_(SCHEDULE, SCHEDULE_COUNT) || !this->first_heard_ || now - *this->first_heard_ < ASK_AFTER)
    return;
  if (this->asked_ && now - *this->asked_ < ASK_AGAIN)
    return;
  this->asked_ = now;
  this->registers_[COUNTER] = 0;
  this->log_("asking the panel for its schedule");
}

bool Module::knows_(int first, int count) const {
  for (int reg = first; reg < first + count; reg++) {
    if (!this->known_[reg])
      return false;
  }
  return true;
}

std::vector<uint8_t> Module::read_(int start, int count, double now) {
  std::vector<uint16_t> values;
  for (int reg = start; reg < start + count; reg++)
    values.push_back(reg < REGISTERS ? this->registers_[reg] : 0);
  const uint16_t mailbox = this->registers_[MAILBOX];
  const auto [first, needed] = reads(mailbox);
  if (!this->pending_.empty() && needed && start <= first && first + needed <= start + count) {
    for (const auto &[reg, value] : this->pending_)
      values[reg - start] = value;
    this->pending_read_ = true;
    if (mailbox == SCHEDULE_COMMAND) {
      // The panel has another schedule now, and writes it only when asked: the module asks, and
      // does not know it until it comes.
      for (int reg = SCHEDULE; reg < SCHEDULE + SCHEDULE_COUNT; reg++)
        this->known_[reg] = false;
      this->registers_[COUNTER] = 0;
      this->asked_ = now;
    }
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
      // pushes register 1 with its state, which must not wipe a command; nor registers it has not
      // read yet.
      if (values[i] == 0 && this->delivered_ && this->taken_()) {
        this->log_("command taken by the panel");
        this->clear_();
      }
    } else if (reg < REGISTERS) {
      this->registers_[reg] = values[i];
      this->known_[reg] = true;
      if (reg == POWER && values[i])
        this->power_ = values[i];
    }
  }
}

bool Module::taken_() const { return reads(this->registers_[MAILBOX]).second == 0 || this->pending_read_; }

void Module::expire_(double now) {
  if (this->registers_[MAILBOX] && this->delivered_ && now - *this->delivered_ >= COMMAND_TTL) {
    this->log_("command not taken by the panel: cleared");
    this->clear_();
  }
}

void Module::clear_() {
  this->registers_[MAILBOX] = 0;
  this->pending_.clear();
  this->pending_read_ = false;
  this->delivered_.reset();
}

void Module::log_(const char *message) const {
  if (this->logger_ != nullptr)
    this->logger_(message);
}

}  // namespace thermorossi_rs485
}  // namespace esphome
