#include <gtest/gtest.h>
#include "web/WebServer.hpp"
#if !defined(_WIN32)
#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>
#include <cerrno>
#include <limits>

using namespace windmi;
namespace {
// Exercise the production Mongoose handler; do not test the unused JsonHelpers path.
std::string getStatus(WebServer& server, int port)
{
  struct Socket
  {
    int fd;
    ~Socket()
    {
      if (fd >= 0)
        close(fd);
    }
  } socket{::socket(AF_INET, SOCK_STREAM, 0)};
  if (socket.fd < 0)
    return {};
  sockaddr_in address{};
  address.sin_family = AF_INET;
  address.sin_port = htons(port);
  address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  if (connect(socket.fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0)
    return {};
  const std::string request =
      "GET /api/status HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n";
  if (send(socket.fd, request.data(), request.size(), 0) != static_cast<ssize_t>(request.size()))
    return {};
  std::string response;
  for (int i = 0; i < 500; ++i)
  {
    server.pollOnce(2);
    char buffer[8192];
    const auto count = recv(socket.fd, buffer, sizeof(buffer), MSG_DONTWAIT);
    if (count > 0)
      response.append(buffer, static_cast<size_t>(count));
    else if (count == 0)
      break;
    else if (errno != EAGAIN && errno != EWOULDBLOCK)
      break;
  }
  const auto split = response.find("\r\n\r\n");
  return split == std::string::npos ? std::string{} : response.substr(split + 4);
}
} // namespace
TEST(DiagnosticsHttpTest, ProductionHandlerPreservesNullZeroHighBitsAndAge)
{
  CmdQueue commands;
  StatusQueue snapshots;
  StatusSnapshot status;
  status.device_online = true;
  status.diagnostics.observed_at_ms = 31000;
  status.diagnostics.readings[diagnosticIndex(0x1009)] = {0x8001, 1000};
  status.diagnostics.readings[diagnosticIndex(0x0055)] = {0, 31000};
  snapshots.push(status);
  WebServer server(19417, "static", &commands, &snapshots, nullptr);
  const auto json = getStatus(server, 19417);
  ASSERT_FALSE(json.empty());
  EXPECT_EQ(json.back(), '}'); // detect truncated responses
  SCOPED_TRACE(json);
  const auto body = mg_str_n(json.data(), json.size());
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.alarm1.raw", -1), 0x8001);
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.alarm1.ageSeconds", -1), 30);
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.pumpCommand.raw", -1), 0);
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.pumpCommand.ageSeconds", -1), 0);
  EXPECT_NE(json.find("\"raw\":null"), std::string::npos);
  EXPECT_NE(json.find("\"ageSeconds\":null"), std::string::npos);
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.alarm4.address", -1), 0x100C);
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.alarm1.maxAgeSeconds", -1), 180);
  Command command;
  EXPECT_FALSE(commands.pop(command));
}

TEST(DiagnosticsHttpTest, StatusReturnsBoundedHydronicSample)
{
  CmdQueue commands;
  StatusQueue snapshots;
  StatusSnapshot status;
  status.device_online = true;
  status.status_sequence = 42;
  status.hydronic_sample.valid = true;
  status.hydronic_sample.captured_at_epoch_ms = 1796068800123LL;
  status.hydronic_sample.sample_span_ms = 240;
  status.hydronic_sample.leaving_water_temp = 52.2f;
  status.hydronic_sample.entering_water_temp = 44.0f;
  status.hydronic_sample.water_flow = 0.61f;
  status.hydronic_sample.pump_command = 100;
  status.hydronic_sample.leaving_water_temp_valid = true;
  status.hydronic_sample.entering_water_temp_valid = true;
  status.hydronic_sample.water_flow_valid = true;
  status.hydronic_sample.pump_command_valid = true;
  status.hydronic_sample.leaving_water_temp_offset_ms = 20;
  status.hydronic_sample.entering_water_temp_offset_ms = 100;
  status.hydronic_sample.water_flow_offset_ms = 180;
  status.hydronic_sample.pump_command_offset_ms = 240;
  status.heat_output_w = 5816.0f;
  status.heat_output_valid = true;
  status.running_mode = MODE_SET_HEAT_DHW;
  status.running_status = MODE_STATUS_HEAT;
  status.compressor_freq = 580.0f;
  status.outdoor_temp = 5.0f;
  status.ac_power_w = 2574.0f;
  status.power_valid = true;
  snapshots.push(status);

  WebServer server(19420, "static", &commands, &snapshots, nullptr);
  const auto json = getStatus(server, 19420);
  ASSERT_FALSE(json.empty());
  SCOPED_TRACE(json);
  const auto body = mg_str_n(json.data(), json.size());
  bool flag = false;
  EXPECT_TRUE(mg_json_get_bool(body, "$.hydronicSample.valid", &flag));
  EXPECT_TRUE(flag);
  EXPECT_EQ(mg_json_get_long(body, "$.hydronicSample.capturedAtEpochMs", -1),
            1796068800123LL);
  EXPECT_EQ(mg_json_get_long(body, "$.hydronicSample.sampleSpanMs", -1), 240);
  EXPECT_EQ(mg_json_get_long(body, "$.hydronicSample.pumpCommandRaw", -1), 100);
  EXPECT_TRUE(mg_json_get_bool(body, "$.hydronicSample.pumpCommandIsFeedback", &flag));
  EXPECT_FALSE(flag);
  double value = 0;
  EXPECT_TRUE(mg_json_get_num(body, "$.hydronicSample.leavingWaterTemperature", &value));
  EXPECT_NEAR(value, 52.2, 0.001);
  EXPECT_TRUE(mg_json_get_num(body, "$.hydronicSample.enteringWaterTemperature", &value));
  EXPECT_NEAR(value, 44.0, 0.001);
  EXPECT_TRUE(mg_json_get_num(body, "$.hydronicSample.waterFlow", &value));
  EXPECT_NEAR(value, 0.61, 0.001);
  EXPECT_TRUE(mg_json_get_num(body, "$.hydronicSample.deltaC", &value));
  EXPECT_NEAR(value, 8.2, 0.001);
  EXPECT_TRUE(mg_json_get_num(body, "$.hydronicSample.heatOutputW", &value));
  EXPECT_NEAR(value, 5816.0, 0.1);
  EXPECT_EQ(mg_json_get_long(body, "$.hydronicSample.runningModeRaw", -1), MODE_SET_HEAT_DHW);
  EXPECT_EQ(mg_json_get_long(body, "$.hydronicSample.runningStatusRaw", -1), MODE_STATUS_HEAT);
  EXPECT_TRUE(mg_json_get_bool(body, "$.hydronicSample.estimatedElectricalInput", &flag));
  EXPECT_TRUE(flag);
  EXPECT_NE(json.find("\"powerCalibration\":\"hypothesis: AC current = raw / 2; PF = 0.90\""),
            std::string::npos);
}

TEST(DiagnosticsHttpTest, StatusReturnsNullForInvalidHydronicValues)
{
  CmdQueue commands;
  StatusQueue snapshots;
  StatusSnapshot status;
  status.device_online = true;
  status.hydronic_sample.valid = true;
  status.hydronic_sample.leaving_water_temp = std::numeric_limits<float>::quiet_NaN();
  status.hydronic_sample.entering_water_temp = 98.0f;
  status.hydronic_sample.water_flow = 9.0f;
  status.hydronic_sample.pump_command = 100;
  status.hydronic_sample.leaving_water_temp_valid = true;
  status.heat_output_w = 1234.0f;
  snapshots.push(status);

  WebServer server(19421, "static", &commands, &snapshots, nullptr);
  const auto json = getStatus(server, 19421);
  ASSERT_FALSE(json.empty());
  SCOPED_TRACE(json);
  const auto body = mg_str_n(json.data(), json.size());
  bool flag = true;
  EXPECT_TRUE(mg_json_get_bool(body, "$.hydronicSample.valid", &flag));
  EXPECT_FALSE(flag);
  double value = 0;
  EXPECT_FALSE(mg_json_get_num(body, "$.hydronicSample.leavingWaterTemperature", &value));
  EXPECT_FALSE(mg_json_get_num(body, "$.hydronicSample.enteringWaterTemperature", &value));
  EXPECT_FALSE(mg_json_get_num(body, "$.hydronicSample.waterFlow", &value));
  EXPECT_EQ(mg_json_get_long(body, "$.hydronicSample.pumpCommandRaw", -1), -1);
  EXPECT_FALSE(mg_json_get_num(body, "$.hydronicSample.deltaC", &value));
  EXPECT_FALSE(mg_json_get_num(body, "$.hydronicSample.heatOutputW", &value));
  EXPECT_NE(json.find("\"leavingWaterTemperature\":null"), std::string::npos);
  EXPECT_NE(json.find("\"pumpCommandRaw\":null"), std::string::npos);
}

TEST(DiagnosticsHttpTest, HydronicValuesAreRoundedToTheirRealPrecision)
{
  CmdQueue commands;
  StatusQueue snapshots;
  StatusSnapshot status;
  status.device_online = true;
  status.hydronic_sample.valid = true;
  status.hydronic_sample.leaving_water_temp = 53.7f;
  status.hydronic_sample.entering_water_temp = 50.7f;
  status.hydronic_sample.water_flow = 1.07f;
  status.hydronic_sample.pump_command = 100;
  status.hydronic_sample.leaving_water_temp_valid = true;
  status.hydronic_sample.entering_water_temp_valid = true;
  status.hydronic_sample.water_flow_valid = true;
  status.hydronic_sample.pump_command_valid = true;
  status.heat_output_w = 3732.5166f;
  status.heat_output_valid = true;
  status.ac_power_w = 1980.0f;
  status.power_valid = true;
  snapshots.push(status);

  WebServer server(19422, "static", &commands, &snapshots, nullptr);
  const auto json = getStatus(server, 19422);
  SCOPED_TRACE(json);
  // No float32 noise such as 53.7000007629 in an operator-facing payload.
  EXPECT_NE(json.find("\"leavingWaterTemperature\":53.7,"), std::string::npos);
  EXPECT_NE(json.find("\"enteringWaterTemperature\":50.7,"), std::string::npos);
  EXPECT_NE(json.find("\"waterFlow\":1.07,"), std::string::npos);
  EXPECT_NE(json.find("\"deltaC\":3.0,"), std::string::npos);
  EXPECT_EQ(json.find("53.700000"), std::string::npos);
}

TEST(DiagnosticsHttpTest, FullRegisterPayloadIsNotTruncatedAtLegacyBufferSize)
{
  CmdQueue commands;
  StatusQueue snapshots;
  StatusSnapshot status;
  status.device_online = true;
  status.diagnostics.observed_at_ms = 86400000;
  for (auto& reading : status.diagnostics.readings)
    reading = {65535, 0};
  snapshots.push(status);
  WebServer server(19418, "static", &commands, &snapshots, nullptr);
  const auto json = getStatus(server, 19418);
  ASSERT_FALSE(json.empty());
  const auto body = mg_str_n(json.data(), json.size());
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.ipmReason.raw", -1), 65535);
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.ipmReason.ageSeconds", -1), 86400);
  EXPECT_EQ(json.back(), '}');
}
TEST(BackupHeaterHttpTest, ProductionHandlerLabelsValidationAndPreservesUnavailableData)
{
  CmdQueue commands;
  StatusQueue snapshots;
  StatusSnapshot status;
  status.device_online = true;
  status.diagnostics.observed_at_ms = 4000;
  status.diagnostics.readings.at(diagnosticIndex(REG_BEFORE_BACKUP_HEATER_TEMP)) = {310, 1100};
  status.diagnostics.readings.at(diagnosticIndex(REG_LEAVING_WATER_TEMP)) = {336, 1000};
  status.diagnostics.readings.at(diagnosticIndex(REG_WATER_FLOW)) = {107, 3000};
  snapshots.push(status);
  WebServer server(19419, "static", &commands, &snapshots, nullptr);
  auto json = getStatus(server, 19419);
  auto body = mg_str_n(json.data(), json.size());
  bool valid = false;
  EXPECT_TRUE(mg_json_get_bool(body, "$.backupHeater.measurementValid", &valid));
  EXPECT_TRUE(valid);
  double watts = 0;
  EXPECT_TRUE(mg_json_get_num(body, "$.backupHeater.estimatedAddedHeatW", &watts));
  EXPECT_NEAR(watts, 3234.8, .1);
  double flow = 0;
  EXPECT_TRUE(mg_json_get_num(body, "$.backupHeater.flowM3h", &flow));
  EXPECT_NEAR(flow, 1.07, .0001);
  EXPECT_NE(json.find("\"status\":\"unvalidated\""), std::string::npos);
  EXPECT_EQ(mg_json_get_long(body, "$.diagnostics.registers.backupWarmup.maxAgeSeconds", -1), 480);
  status.diagnostics.readings.at(diagnosticIndex(REG_BEFORE_BACKUP_HEATER_TEMP)).raw.reset();
  snapshots.push(status);
  json = getStatus(server, 19419);
  EXPECT_NE(json.find("\"estimatedAddedHeatW\":null"), std::string::npos);
  EXPECT_NE(json.find("\"reason\":\"missing_temperature\""), std::string::npos);
  Command command;
  EXPECT_FALSE(commands.pop(command));
}
#endif
