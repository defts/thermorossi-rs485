#pragma once

#include "esphome/components/switch/switch.h"
#include "esphome/core/helpers.h"

#include "thermorossi_rs485.h"

namespace esphome {
namespace thermorossi_rs485 {

// The stove's on/off switch. Its state is the status the panel reports, never the command sent:
// a refused or ignored command shows as the switch going back.
class StoveSwitch : public switch_::Switch, public Parented<ThermorossiRS485> {
 protected:
  void write_state(bool state) override { this->parent_->command(state); }
};

// The panel's weekly schedule, on or off. Its state is the panel's flag, never the command sent.
class ScheduleSwitch : public switch_::Switch, public Parented<ThermorossiRS485> {
 protected:
  void write_state(bool state) override { this->parent_->switch_schedule(state); }
};

}  // namespace thermorossi_rs485
}  // namespace esphome
