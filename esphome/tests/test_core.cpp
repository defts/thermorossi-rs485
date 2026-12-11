// Unit tests of the component's core: the CRC, the frame parser, the module and the decoding.
// Named as their Python counterparts in tests/, where there is one.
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

constexpr int STATUS = 6, FLAGS = 7, ALARMS_LOW = 8, ALARMS_HIGH = 9, PELLETS = 10, SETPOINT = 15, CLOCK = 22;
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

void week_text_groups_days_alike() {
  Week week;
  for (int day = 0; day < 5; day++)
    week[day] = {{6 << 8 | 30, 9 << 8}, {17 << 8 | 30, 22 << 8}};
  week[5] = {{8 << 8, 23 << 8}};
  CHECK(week_text(week) == "Mon-Fri 06:30-09:00 17:30-22:00; Sat 08:00-23:00");
  CHECK(week_text(Week{}) == "none");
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
    TEST(the_link_drops_when_the_panel_stops_polling),
    TEST(a_long_silence_of_the_board_does_not_count_as_auger_time),
    TEST(the_auger_run_time_is_rounded_as_python_rounds),
    TEST(writes_to_the_board_are_heard_too),
    TEST(alarms_are_named_from_both_registers),
    TEST(the_alarm_status_is_an_alarm_even_without_bits),
    TEST(low_pellets),
    TEST(statuses_of_a_stove_that_is_on),
    TEST(an_unknown_status_keeps_its_code),
    TEST(an_unknown_phase_is_unknown),
    TEST(the_setpoint_is_in_quarter_degrees_and_0_is_none),
    TEST(the_clock_offset_goes_the_short_way_round_the_week),
    TEST(an_impossible_clock_is_unknown),
    TEST(a_schedule_with_a_missing_register_is_unknown),
    TEST(the_clock_offset_is_taken_when_the_clock_turns),
    TEST(week_text_groups_days_alike),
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
