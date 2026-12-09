/* bms_link.c'yi PC'de derleyip çıktısını Python tarafıyla karşılaştırmak için. */
#include <stdio.h>
#include "../firmware/bms_link.h"

static uint8_t last_cmd = 0;
static uint8_t handler(uint8_t cmd, const uint8_t *p, uint8_t len) { (void)p; (void)len; last_cmd = cmd; return 0; }

static void hex(const uint8_t *b, size_t n) { for (size_t i = 0; i < n; i++) printf("%02X", b[i]); printf("\n"); }

int main(void)
{
    bms_meas_t m = {0};
    uint8_t f[BMS_LINK_MAX_FRAME];
    m.time_ms = 123456; m.n_cells = 8; m.n_temps = 4;
    for (int i = 0; i < 8; i++) m.cell_mv[i] = (uint16_t)(3700 + i);
    m.temp_dc[0] = 250; m.temp_dc[1] = 265; m.temp_dc[2] = BMS_TEMP_NOT_PRESENT; m.temp_dc[3] = -32;
    m.pack_mv = 29628; m.current_ma = -1234; m.balance_mask = 4; m.status = 0x100; m.soc_cpct = 0xFFFF;
    printf("CRC %04X\n", bms_crc16((const uint8_t *)"123456789", 9));
    printf("MEAS "); hex(f, bms_build_measurement_frame(&m, 7, f));
    bms_can_msg_t c[BMS_CAN_MAX_MSGS];
    size_t n = bms_build_can_msgs(&m, 7, BMS_CAN_BASE_ID, c);
    for (size_t k = 0; k < n; k++) { printf("CAN %03X ", (unsigned)c[k].id); hex(c[k].data, 8); }
    /* komut çerçevesi: SET_BALANCE 0x0081 (Python ile üretilmiş) stdin'den */
    char line[600]; uint8_t ack[BMS_LINK_MAX_FRAME]; bms_rx_t rx; bms_rx_init(&rx);
    if (fgets(line, sizeof line, stdin)) {
        unsigned v;
        for (char *p = line; sscanf(p, "%2x", &v) == 1; p += 2) {
            size_t an = bms_rx_byte(&rx, (uint8_t)v, handler, ack);
            if (an) { printf("ACK "); hex(ack, an); }
        }
    }
    printf("LASTCMD %02X\n", last_cmd);
    return 0;
}
