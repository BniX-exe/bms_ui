/*
 * bms_link.h - TMS570 -> PC BMS haberleşme protokolü (sürüm 1)
 *
 * PC arayüzü (BMS_UI) ile aynı çerçeve formatı. Ayrıntı: docs/PROTOKOL.md
 *
 * - Donanımdan bağımsızdır: bayt gönderme işi kullanıcıya bırakılır
 *   (HALCoGen sciSend / canTransmit örnekleri bms_link_example.c içinde).
 * - Tüm alanlar KÜÇÜK-UÇLU (little-endian) yazılır. TMS570 big-endian
 *   olduğundan struct'ı doğrudan memcpy ile GÖNDERMEYİN; bu kütüphane alanları
 *   bayt bayt kaydırarak yazar, işlemcinin endian'ı fark etmez.
 */
#ifndef BMS_LINK_H
#define BMS_LINK_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define BMS_LINK_VERSION        1u
#define BMS_LINK_SOF0           0xAAu
#define BMS_LINK_SOF1           0x55u
#define BMS_LINK_MAX_PAYLOAD    255u
#define BMS_LINK_MAX_FRAME      (2u + 4u + BMS_LINK_MAX_PAYLOAD + 2u)

#define BMS_MAX_CELLS           16u
#define BMS_MAX_TEMPS           16u

/* Çerçeve tipleri */
#define BMS_TYPE_MEASUREMENT    0x01u
#define BMS_TYPE_TEXT           0x02u
#define BMS_TYPE_CMD            0x10u
#define BMS_TYPE_ACK            0x7Fu

/* Komut kodları (PC -> MCU) */
#define BMS_CMD_PING            0x01u
#define BMS_CMD_SET_BALANCE     0x02u   /* u16 mask           */
#define BMS_CMD_SET_AUTO_BAL    0x03u   /* u8 en, u16 eşik_mV */
#define BMS_CMD_SET_PERIOD      0x04u   /* u16 periyot_ms     */
#define BMS_CMD_CLEAR_FAULTS    0x05u

/* status kelimesi bitleri (PC tarafı: bms_ui/model.py STATUS_BITS) */
#define BMS_STATUS_COMM_ERR     (1u << 0)   /* bq76PL455 haberleşme hatası   */
#define BMS_STATUS_HW_FAULT     (1u << 1)   /* nFAULT pini aktif             */
#define BMS_STATUS_HW_OV        (1u << 2)   /* donanım OV                    */
#define BMS_STATUS_HW_UV        (1u << 3)   /* donanım UV                    */
#define BMS_STATUS_TEMP_OPEN    (1u << 4)   /* termistör açık devre          */
#define BMS_STATUS_ADC_ERR      (1u << 5)   /* LTC2484 akım ADC hatası       */
#define BMS_STATUS_CHG_OPEN     (1u << 6)   /* şarj FET/kontaktör açık       */
#define BMS_STATUS_DSG_OPEN     (1u << 7)   /* deşarj FET/kontaktör açık     */
#define BMS_STATUS_AUTO_BAL     (1u << 8)   /* MCU otomatik dengeliyor       */
#define BMS_STATUS_WDG_RESET    (1u << 15)  /* watchdog reset sonrası        */

#define BMS_TEMP_NOT_PRESENT    ((int16_t)-32768)
#define BMS_SOC_NOT_AVAILABLE   0xFFFFu

/* CAN eşlemesi (11-bit ID) */
#define BMS_CAN_BASE_ID         0x100u
#define BMS_CAN_CMD_OFFSET      0x10u
#define BMS_CAN_ACK_OFFSET      0x11u
#define BMS_CAN_MAX_MSGS        11u

typedef struct {
    uint32_t time_ms;                 /* açılıştan beri ms              */
    uint8_t  n_cells;
    uint16_t cell_mv[BMS_MAX_CELLS];  /* hücre gerilimi [mV]            */
    uint8_t  n_temps;
    int16_t  temp_dc[BMS_MAX_TEMPS];  /* sıcaklık [0.1 °C]              */
    uint32_t pack_mv;                 /* paket gerilimi [mV]            */
    int32_t  current_ma;              /* akım [mA], + şarj / - deşarj   */
    uint16_t balance_mask;            /* bit i: hücre i+1 dengeleniyor  */
    uint16_t status;                  /* BMS_STATUS_*                   */
    uint16_t soc_cpct;                /* SoC [0.01 %], yoksa 0xFFFF     */
} bms_meas_t;

typedef struct {
    uint32_t id;
    uint8_t  data[8];
} bms_can_msg_t;

/* PC'den gelen komutları işleyecek geri çağırma.
 * Dönüş: 0 = başarılı, diğer = hata kodu (ACK ile PC'ye gider). */
typedef uint8_t (*bms_cmd_handler_t)(uint8_t cmd, const uint8_t *param, uint8_t len);

/* Gelen bayt akışını çözen durum makinesi */
typedef struct {
    uint8_t  buf[BMS_LINK_MAX_FRAME];
    uint16_t idx;
    uint16_t need;
    uint32_t crc_errors;
} bms_rx_t;

uint16_t bms_crc16(const uint8_t *data, size_t len);

/* Ölçüm çerçevesi oluşturur. out en az BMS_LINK_MAX_FRAME bayt olmalı.
 * Dönüş: çerçeve uzunluğu (bayt), hata durumunda 0. */
size_t bms_build_measurement_frame(const bms_meas_t *m, uint8_t seq, uint8_t *out);

/* Serbest metin çerçevesi (PC olay günlüğünde görünür). */
size_t bms_build_text_frame(const char *text, uint8_t *out);

/* Komut ACK çerçevesi. */
size_t bms_build_ack_frame(uint8_t cmd, uint8_t result, uint8_t *out);

/* CAN mesajlarına böler. Son mesaj BASE+9'dur. Dönüş: mesaj sayısı. */
size_t bms_build_can_msgs(const bms_meas_t *m, uint8_t seq, uint32_t base_id,
                          bms_can_msg_t *out /* [BMS_CAN_MAX_MSGS] */);

/* UART'tan gelen her baytı buraya verin. Tam bir komut çerçevesi gelince
 * handler çağrılır ve ACK çerçevesi ack_out'a yazılır.
 * Dönüş: gönderilecek ACK uzunluğu (0 = gönderilecek bir şey yok). */
void   bms_rx_init(bms_rx_t *rx);
size_t bms_rx_byte(bms_rx_t *rx, uint8_t b, bms_cmd_handler_t handler, uint8_t *ack_out);

/* CAN'den gelen BASE+0x10 mesajı için: handler çağırır, ACK verisini doldurur. */
void   bms_can_handle_cmd(const uint8_t data[8], bms_cmd_handler_t handler, uint8_t ack_data[8]);

#ifdef __cplusplus
}
#endif
#endif /* BMS_LINK_H */
