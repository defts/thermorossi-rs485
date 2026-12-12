#pragma once

#include <string>

#include "esphome/components/text/text.h"
#include "esphome/core/helpers.h"

#include "thermorossi_rs485.h"

namespace esphome {
namespace thermorossi_rs485 {

// A day of the panel's weekly schedule, "06:30-09:00 17:30-22:00". Its state is what the panel
// sends back, never the slots asked for.
class DayText : public text::Text, public Parented<ThermorossiRS485> {
 public:
  void set_day(int day) { this->day_ = day; }

 protected:
  void control(const std::string &value) override { this->parent_->set_day(this->day_, value); }

  int day_{0};
};

}  // namespace thermorossi_rs485
}  // namespace esphome
