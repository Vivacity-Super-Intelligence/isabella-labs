#include "esp_log.h"
#include "evidence.h"

/* No actuator driver or GPIO output is configured in this commissioning image. */
void app_main(void)
{
    ESP_LOGI("vivacity", "VIVACITY_COMMISSIONING motors_disabled " VIVACITY_EVIDENCE_SHA256);
    ESP_LOGI("vivacity", "Target: " CONFIG_IDF_TARGET "; motion requires a qualified arm profile.");
}
