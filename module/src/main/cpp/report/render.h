#pragma once
#include "model.h"
namespace dumper::report {
void field_text(format::Text& text, const Declaration& field);
void method_begin(format::Text& text, const Declaration& method);
void method_end(format::Text& text, const Declaration& method);
void parameter_text(format::Text& text, const Parameter& parameter);
void property_begin(format::Text& text, const Declaration& property);
void property_end(format::Text& text, const Declaration& property);
} // namespace dumper::report
