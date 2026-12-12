// Unit tests of the component's core: the CRC, the frame parser, the module and the decoding.
// Named as their Python counterparts in tests/, where there is one.
#include <algorithm>
#include <array>
#include <cstdio>
#include <iterator>
#include <string>
#include <utility>
#include <vector>

#include "modbus.h"
#include "module.h"
#include "stove.h"

using namespace esphome::thermorossi_rs485;

namespace {

int failures = 0;

#define CHECK(condition) \
  do { \
    if (!(condition)) { \
      std::printf("  %s:%d: CHECK(%s) failed\n", __FILE__, __LINE__, #condition); \
      failures++; \
    } \
  } while (0)

using Bytes = std::vector<uint8_t>;
using Values = std::vector<uint16_t>;
using RegisterValues = std::vector<std::pair<int, uint16_t>>;

Bytes operator+(Bytes a, const Bytes &b) {
  a.insert(a.end(), b.begin(), b.end());
  return a;
}

Bytes with_crc(Bytes body) {
  const uint16_t crc = crc16(body.data(), body.size());
  return body + Bytes{static_cast<uint8_t>(crc & 0xFF), static_cast<uint8_t>(crc >> 8)};
}

Bytes words(const Values &values) {
  Bytes out;
  for (uint16_t value : values)
    out = out + Bytes{static_cast<uint8_t>(value >> 8), static_cast<uint8_t>(value & 0xFF)};
  return out;
}

Bytes read_request(uint8_t address, uint16_t start, uint16_t count) {
  return with_crc(Bytes{address, READ_HOLDING} + words({start, count}));
}

Bytes write_request(uint8_t address, uint16_t start, const Values &values) {
  return with_crc(Bytes{address, WRITE_MULTIPLE} + words({start, static_cast<uint16_t>(values.size())}) +
                  Bytes{static_cast<uint8_t>(2 * values.size())} + words(values));
}

Bytes first(const Bytes &bytes, size_t count) { return Bytes(bytes.begin(), bytes.begin() + count); }

std::vector<Frame> feed(FrameParser &parser, const Bytes &bytes) { return parser.feed(bytes.data(), bytes.size()); }

std::vector<Kind> kinds(const std::vector<Frame> &frames) {
  std::vector<Kind> out;
  for (const Frame &f : frames)
    out.push_back(f.kind);
  return out;
}

// The one frame in `bytes`, read by a fresh parser.
Frame frame(const Bytes &bytes) {
  FrameParser parser;
  std::vector<Frame> frames = feed(parser, bytes);
  CHECK(frames.size() == 1);
  return frames.empty() ? Frame{} : frames[0];
}

// The panel's poll of the module, as heard on the bus.
const Bytes POLL = {0x42, 0x03, 0x00, 0x00, 0x00, 0x04, 0x4a, 0xfa};
// What the module answered to the panel's first poll, as sent on the bus.
const Bytes FRESH_ANSWER = {0x42, 0x03, 0x08, 0x80, 0x00, 0x00, 0x00, 0x00, 0x00, 0x20, 0x06, 0x5e, 0xf0};

// What the module answers to `bytes`, its silence as an empty vector.
Bytes ask(Module &module, const Bytes &bytes, double now) { return module.answer(frame(bytes), now).value_or(Bytes{}); }

Bytes panel_writes(Module &module, uint16_t start, const Values &values, double now) {
  return ask(module, write_request(MODULE, start, values), now);
}

// Registers 0 and 1 of the module, as the panel reads them at `now`.
Values mailbox(Module &module, double now) {
  const Bytes answer = ask(module, POLL, now);
  if (answer.size() < 7)
    return {};
  return {static_cast<uint16_t>(answer[3] << 8 | answer[4]), static_cast<uint16_t>(answer[5] << 8 | answer[6])};
}

void observe(Stove &stove, const Bytes &bytes, double now) {
  FrameParser parser;
  for (const Frame &f : feed(parser, bytes))
    stove.observe(f, now);
}

Registers registers(const RegisterValues &values) {
  Registers out;
  for (const auto &[reg, value] : values)
    out.update(frame(write_request(MODULE, static_cast<uint16_t>(reg), {value})));
  return out;
}

StoveState state_of(const RegisterValues &module, const RegisterValues &board = {},
                    std::optional<int> local_week_minute = {}) {
  return decode(registers(module), registers(board), true, 0.0, local_week_minute);
}

constexpr int STATUS = 6, ALARMS_LOW = 8, ALARMS_HIGH = 9, PELLETS = 10, SETPOINT = 15, CLOCK = 22;
constexpr int PHASE = 35;

// The frame parser.

void the_crc_is_the_one_on_the_bus() {
  CHECK(crc16(POLL.data(), POLL.size() - 2) == 0xFA4A);
  CHECK(read_request(MODULE, 0, 4) == POLL);
}

void a_read_response_takes_its_start_from_the_request_before_it() {
  FrameParser parser;
  const std::vector<Frame> frames = feed(parser, read_request(BOARD, 30, 2) + read_response(BOARD, {7, 8}));
  CHECK(kinds(frames) == std::vector<Kind>({Kind::READ_REQUEST, Kind::READ_RESPONSE}));
  CHECK(frames.size() == 2 && frames[1].start == 30 && frames[1].values == Values({7, 8}));
}

void a_read_response_is_paired_with_its_request_across_a_silence() {
  FrameParser parser;
  feed(parser, read_request(BOARD, 30, 2));
  parser.gap();
  const std::vector<Frame> frames = feed(parser, read_response(BOARD, {7, 8}));
  CHECK(frames.size() == 1 && frames[0].start == 30);
}

void a_read_response_without_its_request_has_no_start() {
  const Frame response = frame(read_response(BOARD, {7, 8}));
  CHECK(response.kind == Kind::READ_RESPONSE && !response.start && response.values == Values({7, 8}));
}

void a_write_and_its_answer() {
  FrameParser parser;
  const std::vector<Frame> frames = feed(parser, write_request(MODULE, 1, {0, 7}) + write_response(MODULE, 1, 2));
  CHECK(kinds(frames) == std::vector<Kind>({Kind::WRITE_REQUEST, Kind::WRITE_RESPONSE}));
  CHECK(!frames.empty() && frames[0].start == 1 && frames[0].values == Values({0, 7}));
}

void a_frame_split_across_reads_comes_out_whole() {
  Values values;
  for (uint16_t v = 0; v < 32; v++)
    values.push_back(v);
  const Bytes data = read_request(BOARD, 0, 32) + read_response(BOARD, values);
  FrameParser parser;
  CHECK(kinds(feed(parser, first(data, 20))) == std::vector<Kind>({Kind::READ_REQUEST}));
  const std::vector<Frame> frames = feed(parser, Bytes(data.begin() + 20, data.end()));
  CHECK(frames.size() == 1 && frames[0].kind == Kind::READ_RESPONSE && frames[0].values == values);
  FrameParser byte_by_byte;
  size_t count = 0;
  for (uint8_t byte : data)
    count += byte_by_byte.feed(&byte, 1).size();
  CHECK(count == 2 && byte_by_byte.dropped() == 0);
}

void garbage_before_a_frame_is_dropped() {
  FrameParser parser;
  const std::vector<Frame> frames = feed(parser, Bytes{0x00, 0xff, 0x12} + POLL);
  CHECK(frames.size() == 1 && frames[0].raw == POLL);
  CHECK(parser.dropped() == 3);
}

void a_gap_drops_an_unfinished_frame() {
  FrameParser parser;
  CHECK(feed(parser, first(POLL, 5)).empty());
  parser.gap();
  CHECK(parser.dropped() == 5);
  const std::vector<Frame> frames = feed(parser, POLL);
  CHECK(frames.size() == 1 && frames[0].raw == POLL);
}

void a_single_write_and_its_echo() {
  const Bytes request = with_crc({MODULE, WRITE_SINGLE, 0, 1, 0x5A, 0});
  FrameParser parser;
  const std::vector<Frame> frames = feed(parser, request + request);
  CHECK(kinds(frames) == std::vector<Kind>({Kind::WRITE_REQUEST, Kind::WRITE_RESPONSE}));
  CHECK(!frames.empty() && frames[0].start == 1 && frames[0].values == Values({0x5A00}));
}

void an_exception_answer() { CHECK(frame(with_crc({MODULE, 0x83, 2})).kind == Kind::EXCEPTION); }

void a_read_of_no_register_is_not_a_frame() {
  FrameParser parser;
  CHECK(feed(parser, with_crc({MODULE, READ_HOLDING, 0, 0, 0, 0})).empty());
  parser.gap();
  CHECK(parser.dropped() == 8);
}

void a_write_whose_sizes_disagree_is_not_a_frame() {
  FrameParser parser;
  CHECK(feed(parser, with_crc({MODULE, WRITE_MULTIPLE, 0, 1, 0, 2, 2, 0, 0})).empty());
}

void an_unknown_function_is_dropped() {
  FrameParser parser;
  CHECK(feed(parser, with_crc({MODULE, 43, 1, 2})).empty());
  parser.gap();
  CHECK(parser.dropped() == 6);
}

void bytes_waiting_for_their_frame_are_buffered() {
  FrameParser parser;
  CHECK(feed(parser, POLL + first(read_request(BOARD, 0, 32), 3)).size() == 1);
  CHECK(parser.buffered() == 3);
}

// The module.

void a_fresh_module_answers_as_the_official_one() {
  Module module;
  CHECK(ask(module, POLL, 0.0) == FRESH_ANSWER);
}

void a_command_goes_in_the_mailbox_with_the_counter_up() {
  Module module;
  module.send(Command::ON);
  CHECK(mailbox(module, 0.0) == Values({0x8001, 0x5A00}));
  module.send(Command::OFF);
  CHECK(mailbox(module, 0.1) == Values({0x8002, 0xA500}));
}

void the_counter_wraps_and_keeps_its_high_bit() {
  Module module;
  panel_writes(module, 0, {0xFFFF}, 0.0);
  module.send(Command::OFF);
  CHECK(mailbox(module, 0.0).at(0) == 0x8000);
}

void the_panel_clears_the_command_it_took() {
  Module module;
  module.send(Command::ON);
  mailbox(module, 0.0);
  CHECK(panel_writes(module, 1, Values(24, 0), 1.0) == with_crc({MODULE, WRITE_MULTIPLE, 0, 1, 0, 24}));
  CHECK(mailbox(module, 2.0) == Values({0x8001, 0}));
}

void the_panel_does_not_wipe_a_command_it_has_not_read() {
  Module module;
  module.send(Command::ON);
  panel_writes(module, 1, {0, 0, 0x2000}, 0.0);
  CHECK(mailbox(module, 0.1) == Values({0x8001, 0x5A00}));
  CHECK(mailbox(module, 0.2).at(1) == 0x5A00);
}

void a_command_the_panel_ignores_is_cleared() {
  Module module;
  module.send(Command::OFF);
  mailbox(module, 10.0);
  CHECK(mailbox(module, 14.9).at(1) == 0xA500);
  CHECK(mailbox(module, 15.0).at(1) == 0);
}

void a_new_command_replaces_one_still_waiting() {
  Module module;
  module.send(Command::ON);
  CHECK(mailbox(module, 0.0).at(1) == 0x5A00);
  module.send(Command::OFF);  // the delay starts again at the panel's next read
  CHECK(mailbox(module, 6.0).at(1) == 0xA500);
  CHECK(mailbox(module, 10.9).at(1) == 0xA500);
  CHECK(mailbox(module, 11.0).at(1) == 0);
}

void the_panel_state_is_kept_and_read_back() {
  Module module;
  panel_writes(module, 0, {0x8000, 0, 0, 0x2000}, 0.0);
  CHECK(mailbox(module, 0.0) == Values({0x8000, 0}));
  CHECK(ask(module, read_request(MODULE, 3, 1), 0.0) == with_crc({MODULE, READ_HOLDING, 2, 0x20, 0x00}));
}

void registers_past_the_end_read_zero_and_are_not_stored() {
  Module module;
  panel_writes(module, 255, {1, 2}, 0.0);
  CHECK(ask(module, read_request(MODULE, 255, 2), 0.0) == with_crc({MODULE, READ_HOLDING, 4, 0, 1, 0, 0}));
}

void a_single_write_is_echoed() {
  Module module;
  const Bytes request = with_crc({MODULE, WRITE_SINGLE, 0, 3, 0x20, 0});
  CHECK(ask(module, request, 0.0) == request);
}

void the_module_stays_silent_for_others() {
  Module module;
  CHECK(ask(module, read_request(BOARD, 0, 32), 0.0).empty());
  const Bytes answer = ask(module, POLL, 0.0);
  CHECK(!answer.empty() && ask(module, answer, 0.0).empty());
  CHECK(ask(module, with_crc({MODULE, 0x83, 2}), 0.0).empty());
  const Frame other_function{{}, Kind::READ_REQUEST, MODULE, 4, 0, 4, {}};
  CHECK(!module.answer(other_function, 0.0));
}

void commands_need_the_panel_to_poll() {
  StoveState state;
  CHECK(refusal(Command::OFF, state) != nullptr);
  state.panel_link = true;
  CHECK(refusal(Command::OFF, state) == nullptr);
}

void no_start_while_the_fire_shuts_down() {
  StoveState shutting;
  shutting.panel_link = true;
  shutting.phase = "shutting_down";
  CHECK(refusal(Command::ON, shutting) != nullptr);
  CHECK(refusal(Command::OFF, shutting) == nullptr);
}

void the_panel_never_fills_the_mailbox() {
  Module module;
  panel_writes(module, 1, {0x5A00}, 0.0);
  CHECK(mailbox(module, 0.1) == Values({0x8000, 0}));
}

void after_a_long_silence_the_module_starts_afresh() {
  Module module;
  panel_writes(module, 0, {0x8005, 0, 0, 0x2000}, 0.0);
  module.send(Command::ON);  // never read: the stove went off at its main switch
  CHECK(ask(module, POLL, LINK_TIMEOUT + 1.0) == FRESH_ANSWER);
}

// The panel's state, registers 1-24, as it writes it: burning at power 2, or off; fan 1, setpoint
// 22 °C, the schedule on.
void panel_sends_its_settings(Module &module, double now, bool burning = true) {
  Values registers(24, 0);
  registers[3 - 1] = 0x2000;
  registers[6 - 1] = burning ? 3 : 7;
  registers[7 - 1] = burning ? 129 : 1;
  registers[12 - 1] = burning ? 2 : 0;
  registers[13 - 1] = 1;
  registers[15 - 1] = 160;
  panel_writes(module, 1, registers, now);
}

// A week of slots, 06:30-09:00 and 17:30-22:00 every day, as the panel writes it.
Values week_registers() {
  Values week;
  for (int day = 0; day < 7; day++)
    week.insert(week.end(), {6 << 8 | 30, 9 << 8, 17 << 8 | 30, 22 << 8, 0, 0});
  return week;
}

void panel_sends_everything(Module &module, double now) {
  Values registers(66, 0);
  registers[0] = 0x8000;
  registers[3] = 0x2000;
  registers[6] = 7;
  registers[7] = 1;
  registers[13] = 1;
  registers[15] = 160;
  const Values week = week_registers();
  std::copy(week.begin(), week.end(), registers.begin() + 24);
  panel_writes(module, 0, registers, now);
}

// Registers 24-65, as the panel reads them after the schedule command.
Values schedule_read(Module &module, double now) {
  const Bytes answer = ask(module, read_request(MODULE, 24, 42), now);
  Values values;
  for (size_t i = 0; i < 42 && 4 + 2 * i < answer.size(); i++)
    values.push_back(static_cast<uint16_t>(answer[3 + 2 * i] << 8 | answer[4 + 2 * i]));
  return values;
}

Values slice(const Values &values, size_t first, size_t count) {
  return Values(values.begin() + first, values.begin() + first + count);
}

// Registers 7-15, as the panel reads them after the settings command.
Values settings_read(Module &module, double now) {
  const Bytes answer = ask(module, read_request(MODULE, 7, 9), now);
  Values values;
  for (size_t i = 0; i < 9 && 4 + 2 * i < answer.size(); i++)
    values.push_back(static_cast<uint16_t>(answer[3 + 2 * i] << 8 | answer[4 + 2 * i]));
  return values;
}

void a_setting_makes_the_panel_read_the_settings_back_changed() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  CHECK(module.change(POWER_LEVEL, 3) == nullptr);
  CHECK(mailbox(module, 0.1) == Values({0x8001, SETTINGS_COMMAND}));
  CHECK(settings_read(module, 0.2) == Values({129, 0, 0, 0, 0, 3, 1, 0, 160}));
}

void the_panel_state_does_not_undo_a_setting_it_has_not_read() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  module.change(FAN_LEVEL, 4);
  mailbox(module, 0.1);
  panel_sends_its_settings(module, 0.2);  // the flue gas temperature changed
  CHECK(settings_read(module, 0.3).at(13 - 7) == 4);
  CHECK(settings_read(module, 0.4).at(13 - 7) == 4);  // the panel sometimes reads them twice
}

void settings_waiting_together_are_sent_together() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  module.change(POWER_LEVEL, 4);
  module.change(FAN_LEVEL, 3);
  const Values read = settings_read(module, 0.1);
  CHECK(read.at(12 - 7) == 4 && read.at(13 - 7) == 3);
}

void once_the_panel_took_the_settings_its_own_come_back() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  module.change(POWER_LEVEL, 3);
  mailbox(module, 0.1);
  settings_read(module, 0.2);
  panel_sends_its_settings(module, 0.3);  // register 1 at 0: taken; power 2, as the panel says
  CHECK(mailbox(module, 0.4).at(1) == 0);
  CHECK(settings_read(module, 0.5).at(12 - 7) == 2);
}

void on_or_off_replaces_settings_still_waiting() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  module.change(POWER_LEVEL, 3);
  module.send(Command::OFF);
  CHECK(mailbox(module, 0.1).at(1) == static_cast<uint16_t>(Command::OFF));
  CHECK(settings_read(module, 0.2).at(12 - 7) == 2);
}

void no_setting_before_the_panel_sent_its_own() {
  Module module;
  panel_writes(module, 3, {0x2000}, 0.0);
  CHECK(module.change(POWER_LEVEL, 3) != nullptr);
  CHECK(mailbox(module, 0.1) == Values({0x8000, 0}));
}

void after_a_long_silence_a_setting_waits_for_the_panel_settings_again() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  mailbox(module, LINK_TIMEOUT + 1.0);  // the module starts afresh
  CHECK(module.change(FAN_LEVEL, 2) != nullptr);
}

void a_setting_does_not_replace_on_or_off() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  module.send(Command::OFF);
  CHECK(module.change(FAN_LEVEL, 1) != nullptr);
  CHECK(mailbox(module, 0.1).at(1) == static_cast<uint16_t>(Command::OFF));
}

void settings_the_panel_never_reads_are_cleared() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  module.change(POWER_LEVEL, 3);
  mailbox(module, 1.0);
  CHECK(mailbox(module, 6.0).at(1) == 0);
  CHECK(settings_read(module, 6.1).at(12 - 7) == 2);
}

void a_setting_needs_the_panel_to_poll_the_stove_on_and_a_value_in_range() {
  StoveState polled;
  polled.panel_link = true;
  polled.power_level = 2;
  StoveState off = polled;
  off.power_level = 0;
  CHECK(setting_refusal(POWER_LEVEL, 3, StoveState{}) != nullptr);
  CHECK(setting_refusal(FAN_LEVEL, 2, off) != nullptr);
  CHECK(setting_refusal(POWER_LEVEL, 3, polled) == nullptr);
  CHECK(setting_refusal(POWER_LEVEL, 6, polled) != nullptr);
  CHECK(setting_refusal(FAN_LEVEL, 6, polled) == nullptr);
  CHECK(setting_refusal(FAN_LEVEL, 0, polled) != nullptr);
}

void without_the_schedule_the_module_asks_for_it() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  CHECK(mailbox(module, ASK_AFTER - 0.1).at(0) == 0x8000);
  CHECK(mailbox(module, ASK_AFTER).at(0) == 0x0000);
  Values all(66, 0);
  all[0] = 0x8000;  // the panel writes everything, register 0 back to 0x8000 with it
  panel_writes(module, 0, all, ASK_AFTER + 1);
  CHECK(mailbox(module, ASK_AFTER + ASK_AGAIN + 2).at(0) == 0x8000);
}

void no_question_when_the_schedule_comes_first() {
  Module module;
  mailbox(module, 0.0);
  Values all(66, 0);
  all[0] = 0x8000;  // adopted at power-on: everything comes
  panel_writes(module, 0, all, 1.0);
  CHECK(mailbox(module, ASK_AFTER + 1).at(0) == 0x8000);
}

void the_module_asks_again_if_the_panel_did_not_answer() {
  Module module;
  mailbox(module, 0.0);
  CHECK(mailbox(module, ASK_AFTER).at(0) == 0x0000);
  module.send(Command::OFF);  // the counter takes its high bit back
  for (int second = static_cast<int>(ASK_AFTER) + 1; second < static_cast<int>(ASK_AFTER + ASK_AGAIN); second++)
    CHECK(mailbox(module, second).at(0) == 0x8001);
  CHECK(mailbox(module, ASK_AFTER + ASK_AGAIN).at(0) == 0x0000);
}

void a_day_goes_with_the_panel_s_own_other_days() {
  Module module;
  panel_sends_everything(module, 0.0);
  const std::array<uint16_t, 6> tuesday{6 << 8, 9 << 8, 0, 0, 0, 0};
  CHECK(module.set_day(1, tuesday) == nullptr);
  CHECK(mailbox(module, 0.1).at(1) == SCHEDULE_COMMAND);
  const Values week = schedule_read(module, 0.2);
  CHECK(slice(week, 6, 6) == Values(tuesday.begin(), tuesday.end()));
  CHECK(slice(week, 0, 6) == slice(week_registers(), 0, 6));
  CHECK(slice(week, 12, 30) == slice(week_registers(), 12, 30));
}

void days_waiting_together_go_together() {
  Module module;
  panel_sends_everything(module, 0.0);
  module.set_day(5, {8 << 8, 23 << 8, 0, 0, 0, 0});
  module.set_day(6, {});
  const Values week = schedule_read(module, 0.1);
  CHECK(slice(week, 30, 6) == Values({8 << 8, 23 << 8, 0, 0, 0, 0}));
  CHECK(slice(week, 36, 6) == Values(6, 0));
}

void once_the_panel_read_the_week_the_module_asks_for_it_back() {
  Module module;
  panel_sends_everything(module, 0.0);
  module.set_day(0, {});
  mailbox(module, 0.1);
  schedule_read(module, 0.2);
  panel_sends_its_settings(module, 0.3, false);  // register 1 at 0: taken
  CHECK(mailbox(module, 0.4) == Values({0x0000, 0}));
}

void no_day_until_the_panel_sent_the_week_it_took() {
  Module module;
  panel_sends_everything(module, 0.0);
  module.set_day(0, {});
  schedule_read(module, 0.1);
  panel_sends_its_settings(module, 0.2, false);
  // Registers 25-29 still hold Monday's old slots: sent now, they would come back.
  CHECK(module.set_day(1, {}) != nullptr);
  panel_sends_everything(module, 0.5);
  CHECK(module.set_day(1, {}) == nullptr);
}

void the_last_schedule_switch_before_the_panel_reads_wins() {
  Module module;
  panel_sends_its_settings(module, 0.0);  // burning: flags 129
  module.switch_schedule(false);
  module.switch_schedule(true);
  CHECK(settings_read(module, 0.1).at(0) == 129);
}

void a_level_and_the_schedule_switch_go_together() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  module.change(POWER_LEVEL, 3);
  module.switch_schedule(false);
  const Values read = settings_read(module, 0.1);
  CHECK(read.at(0) == 128 && read.at(12 - 7) == 3);
}

void no_day_before_the_panel_sent_its_schedule() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  CHECK(module.set_day(0, {}) != nullptr);
  CHECK(mailbox(module, 0.1).at(1) == 0);
}

void the_schedule_is_turned_off_in_the_flags() {
  Module module;
  panel_sends_its_settings(module, 0.0);  // burning: flags 129
  CHECK(module.switch_schedule(false) == nullptr);
  CHECK(mailbox(module, 0.1).at(1) == SETTINGS_COMMAND);
  CHECK(settings_read(module, 0.2).at(0) == 128);
}

void off_the_panel_gets_back_the_power_level_it_last_burnt_at() {
  Module module;
  panel_sends_its_settings(module, 0.0);
  panel_sends_its_settings(module, 1.0, false);
  CHECK(module.switch_schedule(false) == nullptr);
  const Values read = settings_read(module, 1.1);
  CHECK(read.at(0) == 0 && read.at(12 - 7) == 2);
}

void off_the_schedule_waits_for_a_power_level_seen_burning() {
  Module module;
  panel_sends_its_settings(module, 0.0, false);
  CHECK(module.switch_schedule(false) != nullptr);
  CHECK(mailbox(module, 0.1).at(1) == 0);
}

void a_day_and_a_setting_do_not_mix() {
  Module module;
  panel_sends_everything(module, 0.0);
  panel_sends_its_settings(module, 0.0);
  module.set_day(0, {});
  CHECK(module.change(FAN_LEVEL, 2) != nullptr);
  CHECK(module.switch_schedule(true) != nullptr);
  module.send(Command::OFF);
  CHECK(module.set_day(0, {}) != nullptr);
}

// The stove's state.

void the_link_drops_when_the_panel_stops_polling() {
  Stove stove;
  observe(stove, POLL + write_request(MODULE, STATUS, {3}), 100.0);
  const StoveState linked = stove.state(100.0 + LINK_TIMEOUT, {});
  CHECK(linked.status == std::string("working"));
  CHECK(refusal(Command::OFF, linked) == nullptr);
  const StoveState dropped = stove.state(100.0 + LINK_TIMEOUT + 0.1, {});
  CHECK(!dropped.panel_link);
  CHECK(!dropped.status);  // no longer the panel's word
  CHECK(refusal(Command::OFF, dropped) != nullptr);
}

void a_long_silence_of_the_board_does_not_count_as_auger_time() {
  Stove stove;
  FrameParser parser;
  Values on(32, 0);
  on[2] = 97;
  for (double now : {0.0, 1.0, 10.0}) {
    for (const Frame &f : feed(parser, read_request(BOARD, 0, 32) + read_response(BOARD, on)))
      stove.observe(f, now);
  }
  CHECK(stove.state(10.0, {}).auger_run_time == 1.0);
}

void the_auger_run_time_is_rounded_as_python_rounds() {
  // round(0.25, 1) is 0.2 (a tie, to even) and round(0.15, 1) is 0.1 (0.15 is just below).
  for (const auto &[seconds, rounded] : {std::pair{0.25, 0.2}, std::pair{0.15, 0.1}}) {
    Stove stove;
    observe(stove, write_request(BOARD, 2, {1}), 0.0);
    observe(stove, write_request(BOARD, 2, {0}), seconds);
    CHECK(stove.state(seconds, {}).auger_run_time == rounded);
  }
}

void writes_to_the_board_are_heard_too() {
  Stove stove;
  Values orders(64, 0);
  orders[PHASE - 32] = 14;
  observe(stove, write_request(BOARD, 32, orders), 0.0);
  CHECK(stove.state(0.0, {}).phase == std::string("burning"));
}

void alarms_are_named_from_both_registers() {
  const StoveState state = state_of({{STATUS, 3}, {ALARMS_LOW, 0b11}, {ALARMS_HIGH, 1 << 1}});
  CHECK(state.alarm == true);
  CHECK(state.alarms == std::vector<std::string>({"no_pellets", "ignition_failed", "bit_17"}));
  CHECK(state.alarm_code == ((1u << 17) | 0b11u));
}

void the_alarm_status_is_an_alarm_even_without_bits() {
  CHECK(state_of({{STATUS, 8}, {ALARMS_LOW, 0}, {ALARMS_HIGH, 0}}).alarm == true);
}

void low_pellets() { CHECK(state_of({{PELLETS, 1}}).pellets_low == true); }

void statuses_of_a_stove_that_is_on() {
  std::vector<int> on;
  for (uint16_t code = 0; code < 10; code++) {
    if (state_of({{STATUS, code}}).stove == true)
      on.push_back(code);
  }
  CHECK(on == std::vector<int>({2, 3, 4, 5}));
}

void an_unknown_status_keeps_its_code() {
  const StoveState state = state_of({{STATUS, 0x010C}});
  CHECK(!state.status && state.status_code == 12 && state.stove == false);
}

void cooling_down_counts_as_off() { CHECK(state_of({}, {{PHASE, 2}}).phase == std::string("off")); }

void an_unknown_phase_is_unknown() {
  CHECK(state_of({}, {{PHASE, 14 + 32}}).phase == std::string("burning"));
  CHECK(!state_of({}, {{PHASE, 9}}).phase);
  CHECK(!state_of({}, {{PHASE, 70}}).phase);
}

void the_setpoint_is_in_quarter_degrees_and_0_is_none() {
  CHECK(state_of({{SETPOINT, 160}}).setpoint == 22.0);
  CHECK(!state_of({{SETPOINT, 0}}).setpoint);
}

void the_clock_offset_goes_the_short_way_round_the_week() {
  const int sunday_late = 6 * 1440 + 23 * 60 + 58;
  const uint16_t monday_early = 0 * 2048 + 0 * 64 + 3;  // Monday 00:03
  const StoveState state = state_of({{CLOCK, monday_early}}, {}, sunday_late);
  CHECK(state.stove_clock == std::string("Mon 00:03"));
  CHECK(state.clock_offset == 5);
  const int hour_later = (sunday_late + 60) % (7 * 1440);
  CHECK(state_of({{CLOCK, monday_early}}, {}, hour_later).clock_offset == -55);
}

void an_impossible_clock_is_unknown() {
  CHECK(!state_of({{CLOCK, 0}}).stove_clock);
  CHECK(!state_of({{CLOCK, 7 * 2048}}).stove_clock);
}

void a_schedule_with_a_missing_register_is_unknown() {
  RegisterValues schedule;
  for (int reg = 24; reg < 65; reg++)
    schedule.emplace_back(reg, 0);
  CHECK(!state_of(schedule).week);
  schedule.emplace_back(65, 0);
  CHECK(state_of(schedule).week.has_value());
}

void the_clock_offset_is_taken_when_the_clock_turns() {
  Stove stove;
  observe(stove, POLL + write_request(MODULE, CLOCK, {12 * 64}), 0.0);  // Monday 12:00
  const int turned = 11 * 60 + 59;                                      // the stove is 30 s ahead
  CHECK(stove.state(0.0, turned).clock_offset == 1);
  CHECK(stove.state(5.0, turned + 1).clock_offset == 1);
  CHECK(!stove.state(5.0, std::nullopt).clock_offset);
  observe(stove, POLL + write_request(MODULE, CLOCK, {12 * 64 + 1}), 6.0);
  CHECK(stove.state(6.0, turned + 1).clock_offset == 1);
}

// The texts of the ESPHome entities that stand for the bridge's attributes.

void a_day_reads_its_slots_in_use() {
  CHECK(day_text({{6 << 8 | 30, 9 << 8}, {17 << 8 | 30, 22 << 8}}) == "06:30-09:00 17:30-22:00");
  CHECK(day_text({}).empty());
}

void a_day_written_as_it_reads() {
  std::array<uint16_t, 6> registers{};
  CHECK(parse_day("06:30-09:00 17:30-22:00", registers) == nullptr);
  CHECK(registers == (std::array<uint16_t, 6>{6 << 8 | 30, 9 << 8, 17 << 8 | 30, 22 << 8, 0, 0}));
  CHECK(parse_day("  ", registers) == nullptr);
  CHECK(registers == (std::array<uint16_t, 6>{}));
  CHECK(parse_day("5:00-8:05", registers) == nullptr);
  CHECK(registers == (std::array<uint16_t, 6>{5 << 8, 8 << 8 | 5, 0, 0, 0, 0}));
}

void a_day_that_cannot_be_is_refused() {
  for (const char *text : {"05:00-06:00 07:00-08:00 09:00-10:00 11:00-12:00", "07:00-09:00 08:00-10:00",
                           "09:00-07:00", "07:00-07:00", "24:00-24:30", "07:60-08:00", "07:00", "7h-8h",
                           "07:0-08:00", "007:00-08:00", "22:00-00:00"}) {
    std::array<uint16_t, 6> registers{};
    CHECK(parse_day(text, registers) != nullptr);
  }
}

void alarms_text_names_them_or_says_none() {
  CHECK(alarms_text({"no_pellets", "bit_17"}) == "no_pellets, bit_17");
  CHECK(alarms_text({}) == "none");
}

struct Test {
  const char *name;
  void (*run)();
};

#define TEST(name) {#name, name}

const Test TESTS[] = {
    TEST(the_crc_is_the_one_on_the_bus),
    TEST(a_read_response_takes_its_start_from_the_request_before_it),
    TEST(a_read_response_is_paired_with_its_request_across_a_silence),
    TEST(a_read_response_without_its_request_has_no_start),
    TEST(a_write_and_its_answer),
    TEST(a_frame_split_across_reads_comes_out_whole),
    TEST(garbage_before_a_frame_is_dropped),
    TEST(a_gap_drops_an_unfinished_frame),
    TEST(a_single_write_and_its_echo),
    TEST(an_exception_answer),
    TEST(a_read_of_no_register_is_not_a_frame),
    TEST(a_write_whose_sizes_disagree_is_not_a_frame),
    TEST(an_unknown_function_is_dropped),
    TEST(bytes_waiting_for_their_frame_are_buffered),
    TEST(a_fresh_module_answers_as_the_official_one),
    TEST(a_command_goes_in_the_mailbox_with_the_counter_up),
    TEST(the_counter_wraps_and_keeps_its_high_bit),
    TEST(the_panel_clears_the_command_it_took),
    TEST(the_panel_does_not_wipe_a_command_it_has_not_read),
    TEST(a_command_the_panel_ignores_is_cleared),
    TEST(a_new_command_replaces_one_still_waiting),
    TEST(the_panel_state_is_kept_and_read_back),
    TEST(registers_past_the_end_read_zero_and_are_not_stored),
    TEST(a_single_write_is_echoed),
    TEST(the_module_stays_silent_for_others),
    TEST(commands_need_the_panel_to_poll),
    TEST(no_start_while_the_fire_shuts_down),
    TEST(the_panel_never_fills_the_mailbox),
    TEST(after_a_long_silence_the_module_starts_afresh),
    TEST(a_setting_makes_the_panel_read_the_settings_back_changed),
    TEST(the_panel_state_does_not_undo_a_setting_it_has_not_read),
    TEST(settings_waiting_together_are_sent_together),
    TEST(once_the_panel_took_the_settings_its_own_come_back),
    TEST(on_or_off_replaces_settings_still_waiting),
    TEST(no_setting_before_the_panel_sent_its_own),
    TEST(after_a_long_silence_a_setting_waits_for_the_panel_settings_again),
    TEST(a_setting_does_not_replace_on_or_off),
    TEST(settings_the_panel_never_reads_are_cleared),
    TEST(a_setting_needs_the_panel_to_poll_the_stove_on_and_a_value_in_range),
    TEST(without_the_schedule_the_module_asks_for_it),
    TEST(the_module_asks_again_if_the_panel_did_not_answer),
    TEST(no_question_when_the_schedule_comes_first),
    TEST(a_day_goes_with_the_panel_s_own_other_days),
    TEST(no_day_until_the_panel_sent_the_week_it_took),
    TEST(the_last_schedule_switch_before_the_panel_reads_wins),
    TEST(a_level_and_the_schedule_switch_go_together),
    TEST(days_waiting_together_go_together),
    TEST(once_the_panel_read_the_week_the_module_asks_for_it_back),
    TEST(no_day_before_the_panel_sent_its_schedule),
    TEST(the_schedule_is_turned_off_in_the_flags),
    TEST(off_the_panel_gets_back_the_power_level_it_last_burnt_at),
    TEST(off_the_schedule_waits_for_a_power_level_seen_burning),
    TEST(a_day_and_a_setting_do_not_mix),
    TEST(the_link_drops_when_the_panel_stops_polling),
    TEST(a_long_silence_of_the_board_does_not_count_as_auger_time),
    TEST(the_auger_run_time_is_rounded_as_python_rounds),
    TEST(writes_to_the_board_are_heard_too),
    TEST(alarms_are_named_from_both_registers),
    TEST(the_alarm_status_is_an_alarm_even_without_bits),
    TEST(low_pellets),
    TEST(statuses_of_a_stove_that_is_on),
    TEST(an_unknown_status_keeps_its_code),
    TEST(cooling_down_counts_as_off),
    TEST(an_unknown_phase_is_unknown),
    TEST(the_setpoint_is_in_quarter_degrees_and_0_is_none),
    TEST(the_clock_offset_goes_the_short_way_round_the_week),
    TEST(an_impossible_clock_is_unknown),
    TEST(a_schedule_with_a_missing_register_is_unknown),
    TEST(the_clock_offset_is_taken_when_the_clock_turns),
    TEST(a_day_reads_its_slots_in_use),
    TEST(a_day_written_as_it_reads),
    TEST(a_day_that_cannot_be_is_refused),
    TEST(alarms_text_names_them_or_says_none),
};

}  // namespace

int main() {
  int failed = 0;
  for (const Test &test : TESTS) {
    const int before = failures;
    test.run();
    const bool passed = failures == before;
    failed += !passed;
    std::printf("%s %s\n", passed ? "PASS" : "FAIL", test.name);
  }
  std::printf("%zu tests, %d failed\n", std::size(TESTS), failed);
  return failed ? 1 : 0;
}
