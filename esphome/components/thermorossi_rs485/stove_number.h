#pragma once

#include "esphome/components/number/number.h"
#include "esphome/core/helpers.h"

#include "module.h"
#include "thermorossi_rs485.h"

namespace esphome {
namespace thermorossi_rs485 {

// A level the panel takes from the module. Its state is the level the panel reports, never the one
// asked for: a refused or ignored change shows as the number going back.
class StoveNumber : public number::Number, public Parented<ThermorossiRS485> {
 public:
  void set_setting(const Setting &setting) { this->setting_ = setting; }

 protected:
  void control(float value) override { this->parent_->change(this->setting_, value); }

  Setting setting_{};
};

}  // namespace thermorossi_rs485
}  // namespace esphome
