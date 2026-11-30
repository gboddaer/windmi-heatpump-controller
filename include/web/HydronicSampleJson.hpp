#ifndef WINDMI_WEB_HYDRONIC_SAMPLE_JSON_HPP
#define WINDMI_WEB_HYDRONIC_SAMPLE_JSON_HPP

#include "core/ControlLoop.hpp"

#include <cmath>
#include <iomanip>
#include <sstream>
#include <string>

namespace windmi {
namespace detail {
inline void appendHydronicNumber(std::ostringstream& out, double value, bool valid, int digits = 1)
{
  if (valid && std::isfinite(value))
    out << std::fixed << std::setprecision(digits) << value;
  else
    out << "null";
}
} // namespace detail

inline std::string hydronicSampleJson(const StatusSnapshot& status)
{
  const auto& sample = status.hydronic_sample;
  const bool leaving_valid =
      sample.leaving_water_temp_valid && std::isfinite(sample.leaving_water_temp);
  const bool entering_valid =
      sample.entering_water_temp_valid && std::isfinite(sample.entering_water_temp);
  const bool flow_valid = sample.water_flow_valid && std::isfinite(sample.water_flow);
  const bool heat_valid = status.heat_output_valid && std::isfinite(status.heat_output_w);
  const bool power_valid = status.power_valid && std::isfinite(status.ac_power_w);
  // A consumer relying on this flag must never see valid=true beside null values.
  const bool sample_valid = sample.valid && leaving_valid && entering_valid && flow_valid &&
                            sample.pump_command_valid;

  std::ostringstream out;
  out << "{\"valid\":" << (sample_valid ? "true" : "false")
      << ",\"capturedAtEpochMs\":" << sample.captured_at_epoch_ms
      << ",\"sampleSpanMs\":" << sample.sample_span_ms
      << ",\"leavingWaterTemperature\":";
  detail::appendHydronicNumber(out, sample.leaving_water_temp, leaving_valid);
  out << ",\"leavingWaterTemperatureValid\":" << (leaving_valid ? "true" : "false")
      << ",\"leavingWaterTemperatureOffsetMs\":" << sample.leaving_water_temp_offset_ms
      << ",\"enteringWaterTemperature\":";
  detail::appendHydronicNumber(out, sample.entering_water_temp, entering_valid);
  out << ",\"enteringWaterTemperatureValid\":" << (entering_valid ? "true" : "false")
      << ",\"enteringWaterTemperatureOffsetMs\":" << sample.entering_water_temp_offset_ms
      << ",\"waterFlow\":";
  detail::appendHydronicNumber(out, sample.water_flow, flow_valid, 2);
  out << ",\"waterFlowValid\":" << (flow_valid ? "true" : "false")
      << ",\"waterFlowOffsetMs\":" << sample.water_flow_offset_ms
      << ",\"pumpCommandRaw\":";
  if (sample.pump_command_valid)
    out << sample.pump_command;
  else
    out << "null";
  out << ",\"pumpCommandValid\":" << (sample.pump_command_valid ? "true" : "false")
      << ",\"pumpCommandOffsetMs\":" << sample.pump_command_offset_ms
      << ",\"pumpCommandIsFeedback\":false,\"deltaC\":";
  detail::appendHydronicNumber(out, sample.leaving_water_temp - sample.entering_water_temp,
                               leaving_valid && entering_valid);
  out << ",\"heatOutputW\":";
  detail::appendHydronicNumber(out, status.heat_output_w, heat_valid, 1);
  out << ",\"heatOutputValid\":" << (heat_valid ? "true" : "false")
      << ",\"runningModeRaw\":" << status.running_mode
      << ",\"runningStatusRaw\":" << status.running_status
      << ",\"compressorRaw\":";
  detail::appendHydronicNumber(out, status.compressor_freq, status.compressor_freq_valid);
  out << ",\"outdoorTemperature\":";
  detail::appendHydronicNumber(out, status.outdoor_temp, status.device_online);
  out << ",\"acPowerW\":";
  detail::appendHydronicNumber(out, status.ac_power_w, power_valid, 1);
  out << ",\"powerValid\":" << (power_valid ? "true" : "false")
      << ",\"estimatedElectricalInput\":true"
      << ",\"powerCalibration\":\"hypothesis: AC current = raw / 2; PF = 0.90\"}";
  return out.str();
}
} // namespace windmi

#endif
