/*
 * bms_link_example.c - LAUNCHXL-TMS57004 (TMS570LS0432) için ÖRNEK entegrasyon
 *
 * DURUM: Taslak. Derlenebilir iskelet + TODO'lar. HALCoGen ile üretilmiş bir
 * CCS projesine eklenmek üzere yazıldı; bq76PL455 ve LTC2484 okuma kısımları
 * mevcut sürücülerinize (ör. TI'nin SLVA635 örnek projesindeki bq76PL455
 * fonksiyonları) bağlanmalıdır.
 *
 * PC bağlantısı iki şekilde seçilebilir (aşağıdaki #define):
 *   BMS_LINK_USE_CAN  = 0 : UART (ÖNERİLEN). TMS570LS0432'de tek SCI/LIN var ve
 *                           bq76PL455'e gidiyor (SLVA635). PC için N2HET ile
 *                           yazılımsal UART kullanılır ve LaunchPad'in kendi USB-seri
 *                           çipine bağlanır: R8 ve R9 sökülür, J4-1 (N2HET[0], TX)
 *                           -> U2 pin 39, J4-2 (N2HET[2], RX) -> U2 pin 38
 *                           (TI E2E; TI TIDM-TMS570BMS referans tasarımı da N2HET UART
 *                           kullanır, sürücü kodu o paketin içinde). PC'de arayüzün
 *                           "Seri port" modu, "XDS100 class USB Serial Port" COM portu.
 *   BMS_LINK_USE_CAN  = 1 : DCAN1 + USB-CAN adaptörü (ileride / araç benzeri senaryo)
 *
 * HALCoGen ayarları (CAN seçeneği için):
 *   - DCAN1 etkin, 500 kbit/s
 *   - Mesaj kutuları 1..11: TX, standart ID 0x100..0x10A (BMS_CAN_BASE_ID + 0..10)
 *   - Mesaj kutusu 12: RX, ID 0x110 (komut), maske tam eşleşme
 *   - Mesaj kutusu 13: TX, ID 0x111 (ACK)
 *   - RTI compare0: 1 ms periyot, bildirim etkin (ms sayacı için)
 *   - GIO: GIOA0 = nWAKE (çıkış), GIOA1 = nFAULT (giriş)  [SLVA635 bağlantısı]
 *   - NOT: LaunchPad'de CAN transceiver olup olmadığını kart şemasından kontrol
 *     edin; yoksa CAN1TX/CAN1RX pinlerine bir transceiver modülü
 *     (ör. 3.3 V SN65HVD230 / TCAN1042V) ve hattın iki ucuna 120 Ω sonlandırma gerekir.
 */
#include <stdint.h>
#include <string.h>
#include "bms_link.h"

#ifndef BMS_HOST_TEST            /* PC'de derleme testi için HALCoGen'siz mod */
#include "sys_common.h"          /* LC43x gibi yeni cihazlarda: "HL_sys_common.h" */
#include "can.h"
#include "sci.h"
#include "gio.h"
#include "rti.h"
#endif

#define BMS_LINK_USE_CAN      0
#define BMS_N_CELLS           8u
#define BMS_N_TEMPS           4u
#define BMS_PERIOD_MS_DEFAULT 200u

/* ---- Akım ölçüm kartı (şönt + INA296 + LTC2484) ----
 * Şönt: Ohmite SH6918F700APEP = 50 µΩ ±%1, 25 W (parça numarasından, DigiKey).
 * 50 µΩ x 20 V/V = INA296 çıkışında yalnızca 1 mV/A: birkaç amperlik test
 * akımlarında sıfır-akım ofseti (INA296 giriş ofseti) belirgin hata yaratır,
 * mutlaka akım yokken ofset kalibrasyonu yapın (current_zero_offset_v).
 * Şemadan (R01_CURRENT_MEAS): R9 = 50 µΩ 25 W "6918 SHUNT 700A", U4 = INA296A2 (20 V/V),
 * U3 = ADA4528 tampon (BUF_OUT test noktası, sayfada geri besleme direnci yok -> kazanç 1),
 * U5 = LTC2484. TODO: INA296 REF bağlantısı ve LTC2484 referans gerilimini ölçün. */
#define SHUNT_MICRO_OHM       50.0f    /* SH6918F700APEP: 50 µΩ (doğrulandı)   */
#define INA296_GAIN           20.0f    /* INA296A2: 20 V/V (şemada A2)      */
#define OPAMP_GAIN            1.0f     /* ADA4528 tampon (şemadan)           */
#define ADC_VREF              5.0f     /* LTC2484 referansı [V]    - DOĞRULAYIN */
#define INA_VREF_MID          2.5f     /* çift yönlü ölçüm orta noktası [V] - ölçün */

static volatile uint32_t g_ms = 0;       /* RTI ile artan ms sayacı */
static uint16_t g_period_ms = BMS_PERIOD_MS_DEFAULT;
static uint8_t  g_auto_balance = 1u;
static uint16_t g_balance_thr_mv = 10u;
static uint16_t g_manual_mask = 0u;
static uint16_t g_latched_status = 0u;
static uint8_t  g_seq = 0u;

/* ===================================================================== */
/* Donanıma özgü kısımlar - kendi sürücülerinize bağlayın                  */
/* ===================================================================== */

/* bq76PL455'ten hücre gerilimleri [mV]. Dönüş: 0 = tamam. */
static int bq_read_cells(uint16_t *mv, uint8_t n)
{
    /* TODO: TI örnek kodundaki örnekleme komutu + okuma (ReadReg vb.).
     * bq76PL455 ADC kodu 16 bit: V = kod * 5 V / 65535 -> mV'ye çevirin.
     * Dikkat: Cihaz hücreleri genelde EN ÜST hücreden başlayarak döndürür;
     * mv[0] = paketin en altındaki hücre (H1) olacak şekilde sıralayın. */
    uint8_t i;
    for (i = 0; i < n; i++) { mv[i] = 3700u; }
    return 0;
}

/* AUX girişlerindeki termistörlerden sıcaklık [0.1 °C] */
static int bq_read_temps(int16_t *dc, uint8_t n)
{
    /* TODO: AUX kanallarını okuyun, termistör eğrisi (Beta veya tablo)
     * ile °C'ye çevirin. Açık devre ise BMS_TEMP_NOT_PRESENT yazın ve
     * BMS_STATUS_TEMP_OPEN bitini kurun. */
    uint8_t i;
    for (i = 0; i < n; i++) { dc[i] = 250; }
    return 0;
}

/* Dengeleme maskesini bq76PL455'e yaz */
static void bq_set_balance(uint16_t mask)
{
    /* TODO: Hücre dengeleme etkinleştirme kaydına (veri sayfasında CBENBL)
     * maskeyi yazın; dengeleme süresini (CBCONFIG) ayarlayın.
     * Kayıt adres ve bit sırasını bq76PL455A-Q1 veri sayfasından doğrulayın. */
    (void)mask;
}

/* LTC2484'ten akım [mA] (SPI). Dönüş: 0 = tamam. */
static int current_read_ma(int32_t *ma)
{
    /* TODO: MibSPI/SPI ile LTC2484 dönüşümünü okuyun, durum bitlerini
     * (EOC/SIG) ayıklayıp işaretli koda çevirin:
     *   v_adc = kod / 2^24 * ADC_VREF            (veri sayfasındaki ölçeğe göre)
     *   i_A   = (v_adc - INA_VREF_MID) / (INA296_GAIN * OPAMP_GAIN * SHUNT_MICRO_OHM * 1e-6)
     * INA_VREF_MID'i akım sıfırken ölçülen gerçek değerle değiştirin (ofset kalibrasyonu).
     * Yön işareti: + şarj, - deşarj olacak şekilde ayarlayın. */
    *ma = 0;
    return 0;
}

static uint8_t nfault_active(void)
{
#ifndef BMS_HOST_TEST
    return (gioGetBit(gioPORTA, 1u) == 0u) ? 1u : 0u;   /* nFAULT aktif-düşük */
#else
    return 0u;
#endif
}

/* ===================================================================== */
/* PC'ye gönderme                                                          */
/* ===================================================================== */

#if BMS_LINK_USE_CAN
static void bms_send(const bms_meas_t *m)
{
    bms_can_msg_t msgs[BMS_CAN_MAX_MSGS];
    size_t n = bms_build_can_msgs(m, g_seq, BMS_CAN_BASE_ID, msgs);
    size_t k;
    for (k = 0; k < n; k++) {
        /* HALCoGen'de mesaj kutusu (1 + ID ofseti) bu ID'ye ayarlı olmalı */
        uint32_t box = 1u + (msgs[k].id - BMS_CAN_BASE_ID);
#ifndef BMS_HOST_TEST
        while (canTransmit(canREG1, box, msgs[k].data) == 0u) { /* kutu meşgul */ }
#else
        (void)box;
#endif
    }
}
#else
static void bms_uart_send(const uint8_t *buf, size_t len)
{
    /* TODO: N2HET yazılımsal UART'a yazın (TIDM-TMS570BMS'teki HET UART sürücüsü).
     * 115200 baud yeterli: 8 hücre + 4 sensör, 5 Hz'de ~300 B/s. N2HET UART
     * yavaş kalırsa 57600 veya 38400 de yeter. */
    (void)buf; (void)len;
}

static void bms_send(const bms_meas_t *m)
{
    static uint8_t frame[BMS_LINK_MAX_FRAME];
    size_t n = bms_build_measurement_frame(m, g_seq, frame);
    bms_uart_send(frame, n);
}
#endif

/* ===================================================================== */
/* PC'den gelen komutlar                                                   */
/* ===================================================================== */

static uint8_t on_command(uint8_t cmd, const uint8_t *p, uint8_t len)
{
    switch (cmd) {
    case BMS_CMD_PING:
        return 0u;
    case BMS_CMD_SET_BALANCE:
        if (len < 2u) return 1u;
        g_auto_balance = 0u;
        g_manual_mask = (uint16_t)(p[0] | (p[1] << 8)) & (uint16_t)((1u << BMS_N_CELLS) - 1u);
        return 0u;
    case BMS_CMD_SET_AUTO_BAL:
        if (len < 3u) return 1u;
        g_auto_balance = p[0] ? 1u : 0u;
        g_balance_thr_mv = (uint16_t)(p[1] | (p[2] << 8));
        if (!g_auto_balance) g_manual_mask = 0u;
        return 0u;
    case BMS_CMD_SET_PERIOD: {
        uint16_t ms;
        if (len < 2u) return 1u;
        ms = (uint16_t)(p[0] | (p[1] << 8));
        if (ms < 50u || ms > 5000u) return 2u;
        g_period_ms = ms;
        return 0u;
    }
    case BMS_CMD_CLEAR_FAULTS:
        g_latched_status = 0u;
        return 0u;
    default:
        return 0xFFu;   /* bilinmeyen komut */
    }
}

#if BMS_LINK_USE_CAN && !defined(BMS_HOST_TEST)
static void poll_can_commands(void)
{
    uint8_t rx[8], ack[8];
    if (canIsRxMessageArrived(canREG1, 12u)) {
        canGetData(canREG1, 12u, rx);
        bms_can_handle_cmd(rx, on_command, ack);
        canTransmit(canREG1, 13u, ack);
    }
}
#endif

/* UART kullanılıyorsa: alınan her baytı buradan geçirin (ör. RX kesmesinden) */
void bms_on_uart_byte(uint8_t b)
{
    static bms_rx_t rx;
    static uint8_t init = 0u;
    static uint8_t ack[BMS_LINK_MAX_FRAME];
    size_t n;
    if (!init) { bms_rx_init(&rx); init = 1u; }
    n = bms_rx_byte(&rx, b, on_command, ack);
#if !BMS_LINK_USE_CAN
    if (n) bms_uart_send(ack, n);
#else
    (void)n;
#endif
}

/* ===================================================================== */
/* Ana döngü                                                               */
/* ===================================================================== */

static uint16_t compute_balance_mask(const bms_meas_t *m)
{
    uint16_t vmin = 0xFFFFu, mask = 0u;
    uint8_t i;
    if (!g_auto_balance) return g_manual_mask;
    if (m->current_ma < -50) return 0u;          /* deşarjda dengeleme yapma */
    for (i = 0; i < m->n_cells; i++) if (m->cell_mv[i] < vmin) vmin = m->cell_mv[i];
    for (i = 0; i < m->n_cells; i++)
        if ((uint16_t)(m->cell_mv[i] - vmin) > g_balance_thr_mv) mask |= (uint16_t)(1u << i);
    return mask;
}

void bms_task_step(void)   /* her g_period_ms'de bir çağırın */
{
    bms_meas_t m;
    uint8_t i;
    uint32_t sum = 0u;
    memset(&m, 0, sizeof(m));
    m.time_ms = g_ms;
    m.n_cells = BMS_N_CELLS;
    m.n_temps = BMS_N_TEMPS;
    m.status = g_latched_status;

    if (bq_read_cells(m.cell_mv, m.n_cells) != 0) m.status |= BMS_STATUS_COMM_ERR;
    if (bq_read_temps(m.temp_dc, m.n_temps) != 0) m.status |= BMS_STATUS_COMM_ERR;
    for (i = 0; i < m.n_temps; i++)
        if (m.temp_dc[i] == BMS_TEMP_NOT_PRESENT) m.status |= BMS_STATUS_TEMP_OPEN;
    if (current_read_ma(&m.current_ma) != 0) m.status |= BMS_STATUS_ADC_ERR;
    if (nfault_active()) { m.status |= BMS_STATUS_HW_FAULT; g_latched_status |= BMS_STATUS_HW_FAULT; }

    for (i = 0; i < m.n_cells; i++) sum += m.cell_mv[i];
    m.pack_mv = sum;                /* veya bq76PL455 modül gerilimi */
    m.balance_mask = compute_balance_mask(&m);
    bq_set_balance(m.balance_mask);
    if (g_auto_balance) m.status |= BMS_STATUS_AUTO_BAL;
    m.soc_cpct = BMS_SOC_NOT_AVAILABLE;   /* SoC'u PC tahmin etsin (şimdilik) */

    g_seq++;
    bms_send(&m);
}

#ifndef BMS_HOST_TEST
/* RTI compare0 bildirimi (HALCoGen notification.c içinden çağırın) */
void bms_rti_tick_1ms(void) { g_ms++; }

void bms_main_loop(void)
{
    uint32_t next = 0u;
    /* Önceden: systemInit/canInit/gioInit/rtiInit, rtiStartCounter,
     * bq76PL455 uyandırma ve adresleme (SLVA635 örneği). */
    for (;;) {
#if BMS_LINK_USE_CAN
        poll_can_commands();
#endif
        if ((int32_t)(g_ms - next) >= 0) {
            next = g_ms + g_period_ms;
            bms_task_step();
        }
    }
}
#endif
