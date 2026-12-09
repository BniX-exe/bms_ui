/*
 * bms_link.c - TMS570 -> PC BMS haberleşme protokolü (sürüm 1)
 * Endian'dan bağımsız; HALCoGen'e bağımlılığı yoktur.
 */
#include "bms_link.h"
#include <string.h>

static void put_u16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }
static void put_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}
static uint16_t get_u16(const uint8_t *p) { return (uint16_t)(p[0] | ((uint16_t)p[1] << 8)); }

uint16_t bms_crc16(const uint8_t *data, size_t len)
{
    /* CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF. ("123456789" -> 0x29B1) */
    uint16_t crc = 0xFFFFu;
    size_t i;
    uint8_t b;
    for (i = 0; i < len; i++) {
        crc ^= (uint16_t)data[i] << 8;
        for (b = 0; b < 8u; b++) {
            crc = (crc & 0x8000u) ? (uint16_t)((crc << 1) ^ 0x1021u) : (uint16_t)(crc << 1);
        }
    }
    return crc;
}

static size_t finish_frame(uint8_t *out, uint8_t type, uint8_t seq, size_t payload_len)
{
    uint16_t crc;
    out[0] = BMS_LINK_SOF0;
    out[1] = BMS_LINK_SOF1;
    out[2] = BMS_LINK_VERSION;
    out[3] = type;
    out[4] = seq;
    out[5] = (uint8_t)payload_len;
    crc = bms_crc16(&out[2], 4u + payload_len);
    put_u16(&out[6 + payload_len], crc);
    return 6u + payload_len + 2u;
}

size_t bms_build_measurement_frame(const bms_meas_t *m, uint8_t seq, uint8_t *out)
{
    uint8_t *p = &out[6];
    uint8_t i;
    if (m->n_cells > BMS_MAX_CELLS || m->n_temps > BMS_MAX_TEMPS) {
        return 0u;
    }
    put_u32(p, m->time_ms);            p += 4;
    *p++ = m->n_cells;
    for (i = 0; i < m->n_cells; i++) { put_u16(p, m->cell_mv[i]); p += 2; }
    *p++ = m->n_temps;
    for (i = 0; i < m->n_temps; i++) { put_u16(p, (uint16_t)m->temp_dc[i]); p += 2; }
    put_u32(p, m->pack_mv);            p += 4;
    put_u32(p, (uint32_t)m->current_ma); p += 4;
    put_u16(p, m->balance_mask);       p += 2;
    put_u16(p, m->status);             p += 2;
    put_u16(p, m->soc_cpct);           p += 2;
    return finish_frame(out, BMS_TYPE_MEASUREMENT, seq, (size_t)(p - &out[6]));
}

size_t bms_build_text_frame(const char *text, uint8_t *out)
{
    size_t n = strlen(text);
    if (n > BMS_LINK_MAX_PAYLOAD) {
        n = BMS_LINK_MAX_PAYLOAD;
    }
    memcpy(&out[6], text, n);
    return finish_frame(out, BMS_TYPE_TEXT, 0u, n);
}

size_t bms_build_ack_frame(uint8_t cmd, uint8_t result, uint8_t *out)
{
    out[6] = cmd;
    out[7] = result;
    return finish_frame(out, BMS_TYPE_ACK, 0u, 2u);
}

size_t bms_build_can_msgs(const bms_meas_t *m, uint8_t seq, uint32_t base_id, bms_can_msg_t *out)
{
    size_t k = 0;
    uint8_t i, j;
    uint8_t ncm = (uint8_t)((m->n_cells + 3u) / 4u);
    uint8_t ntm = (uint8_t)((m->n_temps + 3u) / 4u);
    if (m->n_cells > BMS_MAX_CELLS || m->n_temps > BMS_MAX_TEMPS) {
        return 0u;
    }
    for (i = 0; i < ncm; i++, k++) {                 /* BASE+0..3: hücreler */
        out[k].id = base_id + i;
        for (j = 0; j < 4u; j++) {
            uint8_t c = (uint8_t)(i * 4u + j);
            put_u16(&out[k].data[j * 2u], (c < m->n_cells) ? m->cell_mv[c] : 0u);
        }
    }
    for (i = 0; i < ntm; i++, k++) {                 /* BASE+4..7: sıcaklıklar */
        out[k].id = base_id + 4u + i;
        for (j = 0; j < 4u; j++) {
            uint8_t c = (uint8_t)(i * 4u + j);
            put_u16(&out[k].data[j * 2u],
                    (uint16_t)((c < m->n_temps) ? m->temp_dc[c] : BMS_TEMP_NOT_PRESENT));
        }
    }
    out[k].id = base_id + 8u;                        /* paket V + akım */
    put_u32(&out[k].data[0], m->pack_mv);
    put_u32(&out[k].data[4], (uint32_t)m->current_ma);
    k++;
    out[k].id = base_id + 10u;                       /* zaman + seq */
    memset(out[k].data, 0, 8);
    put_u32(&out[k].data[0], m->time_ms);
    out[k].data[4] = seq;
    k++;
    out[k].id = base_id + 9u;                        /* durum: EN SON gönderilir */
    put_u16(&out[k].data[0], m->balance_mask);
    put_u16(&out[k].data[2], m->status);
    put_u16(&out[k].data[4], m->soc_cpct);
    out[k].data[6] = m->n_cells;
    out[k].data[7] = m->n_temps;
    k++;
    return k;
}

void bms_rx_init(bms_rx_t *rx)
{
    rx->idx = 0;
    rx->need = 0;
    rx->crc_errors = 0;
}

size_t bms_rx_byte(bms_rx_t *rx, uint8_t b, bms_cmd_handler_t handler, uint8_t *ack_out)
{
    if (rx->idx == 0u) {
        if (b == BMS_LINK_SOF0) { rx->buf[rx->idx++] = b; }
        return 0u;
    }
    if (rx->idx == 1u) {
        if (b == BMS_LINK_SOF1) { rx->buf[rx->idx++] = b; }
        else { rx->idx = (b == BMS_LINK_SOF0) ? 1u : 0u; }
        return 0u;
    }
    rx->buf[rx->idx++] = b;
    if (rx->idx == 6u) {
        rx->need = (uint16_t)(6u + rx->buf[5] + 2u);
    }
    if (rx->idx >= 6u && rx->idx == rx->need) {
        uint8_t len = rx->buf[5];
        uint16_t crc_rx = get_u16(&rx->buf[6 + len]);
        size_t ack_len = 0u;
        rx->idx = 0u;
        if (rx->buf[2] != BMS_LINK_VERSION || bms_crc16(&rx->buf[2], 4u + len) != crc_rx) {
            rx->crc_errors++;
            return 0u;
        }
        if (rx->buf[3] == BMS_TYPE_CMD && len >= 1u && handler != NULL) {
            uint8_t cmd = rx->buf[6];
            uint8_t res = handler(cmd, &rx->buf[7], (uint8_t)(len - 1u));
            ack_len = bms_build_ack_frame(cmd, res, ack_out);
        }
        return ack_len;
    }
    return 0u;
}

void bms_can_handle_cmd(const uint8_t data[8], bms_cmd_handler_t handler, uint8_t ack_data[8])
{
    memset(ack_data, 0, 8);
    ack_data[0] = data[0];
    ack_data[1] = (handler != NULL) ? handler(data[0], &data[1], 7u) : 1u;
}
