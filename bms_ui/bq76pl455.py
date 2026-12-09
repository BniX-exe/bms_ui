"""bq76PL455A-Q1 komut protokolü (PC'nin EVM'e FTDI kablo ile doğrudan bağlandığı mod).

Kaynaklar: TI SLVA617 (yazılım tasarım referansı), bq76PL455A-Q1 veri sayfası,
TI E2E. CRC tanımı SLVA617'deki 8 örnek çerçeveyle doğrulandı
(tests/test_bq76pl455.py).

Komut çerçevesi:
    BAŞLIK | [cihaz adresi] | kayıt adresi (1 veya 2 bayt) | veri | CRC (2 bayt, önce LSB)
    BAŞLIK bit7    = 1 (komut çerçevesi)
           bit6-4  = REQ_TYPE: 000 tek cihaz yanıtlı, 001 tek cihaz yanıtsız,
                     010 grup yanıtlı, 011 grup yanıtsız,
                     110 yayın yanıtlı, 111 yayın yanıtsız
           bit3    = 1 ise 16 bit kayıt adresi
           bit2-0  = veri bayt sayısı (0-6; 7 = 8 bayt)
    Yayın (broadcast) çerçevelerinde cihaz adresi baytı yoktur.
Yanıt çerçevesi:
    (veri bayt sayısı - 1) | veri | CRC
CRC: CRC-16/IBM (ARC): poly 0x8005 (yansıtılmış 0xA001), başlangıç 0, LSB önce.
Çok baytlı kayıt verisi: önce MSB (big-endian).
Kayıt okuma: "yanıtlı yazma" çerçevesi, veri = okunacak bayt sayısı - 1.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

# REQ_TYPE (başlık bit6-4 değeri, zaten kaydırılmış)
SGL_R = 0x00
SGL_NR = 0x10
GRP_R = 0x20
GRP_NR = 0x30
ALL_R = 0x60
ALL_NR = 0x70

# Kayıtlar (ondalık / onaltılık) - SLVA617 ve veri sayfası
REG_CMD = 0x02          # 0x00|adr: senkron örnekle ve gönder
REG_CHANNELS = 0x03     # 4 bayt: [hücre16..1][AUX7..0][iç sıcaklıklar..]
REG_OVERSMPL = 0x07
REG_ADDR = 0x0A
REG_DEV_CNTRL = 0x0C    # 0x08 = otomatik adresleme, 0x40 = kapat (power down)
REG_NCHAN = 0x0D
REG_DEVCONFIG = 0x0E
REG_COMCONFIG = 0x10    # 2 bayt
REG_CBCONFIG = 0x13
REG_TSTCONFIG = 0x1E     # 2 bayt; bit0 MODULE_MON_EN (VMODULE = TOP-GND ölçümü)
REG_CBENBL = 0x14       # 2 bayt, bit0 = hücre 1 (EQ1)
REG_SMPL_DLY1 = 0x3D
REG_CELL_SPER = 0x3E
REG_STATUS = 0x51
REG_FAULT_SUM = 0x52    # 2 bayt
REG_FAULT_UV = 0x54     # 2 bayt, bit i = hücre i+1 (ADC alt sınır)
REG_FAULT_OV = 0x56     # 2 bayt, bit i = hücre i+1 (ADC üst sınır)
REG_FAULT_AUX = 0x58    # 2 bayt
REG_FAULT_2UV = 0x5A    # 2 bayt, bit i = hücre i+1 (karşılaştırıcı alt sınır)
REG_FAULT_2OV = 0x5C    # 2 bayt, bit i = hücre i+1 (karşılaştırıcı üst sınır)
REG_FAULT_COM = 0x5E    # 2 bayt
REG_FAULT_SYS = 0x60    # 1 bayt
REG_FAULT_DEV = 0x61    # 2 bayt (çip arızaları)
REG_FAULT_GPI = 0x63    # 1 bayt
REG_MASK_DEV = 0x6B     # 2 bayt; bit15 kullanıcı checksum, bit14 fabrika checksum, bit13 analog arıza
REG_COMP_UV = 0x8C      # karşılaştırıcı UV eşiği: bit7-1 = n, V = 0.7 + 0.025 n  (0.7-3.875 V)
REG_COMP_OV = 0x8D      # karşılaştırıcı OV eşiği: bit7-1 = n, V = 2.0 + 0.025 n  (2.0-5.175 V)
REG_CSUM = 0xF0         # 4 bayt: saklı kullanıcı checksum'ı (RAM; EEPROM'a ayrıca yakılmadıkça kalıcı değil)
REG_CSUM_RSLT = 0xF4    # 4 bayt: o anki hesaplanan checksum

# DEV_CNTRL bitleri
DEV_CNTRL_SOFT_RESET = 0x80   # cihazı reset durumuna döndürür (RAM kayıtları EEPROM'dan yeniden yüklenir)
DEV_CNTRL_AUTO_ADDRESS = 0x08

# DEVCONFIG (veri sayfası SLUSC51C 7.6.3.9):
#   bit5 REG_DISABLE, bit4 ADDR_SEL (1 = otomatik adresleme), bit3-2 COMP_CONFIG
#   (0 = OV+UV karşılaştırıcı açık, 1 = yalnız OV, 2 = kapalı), bit1 COMP_HYST_EN,
#   bit0 UNLATCHED_FAULT (1 = arızalar kendiliğinden temizlenir, yazma etkisiz).
# TI SLVA617 örneği 0x19 yazar (karşılaştırıcı kapalı + kilitlenmeyen arıza). Bu
# EVM'de FAULT_SUM 0x0980'de takılı kalmanın nedeni buydu: açılışta NCHAN=16 iken
# kullanılmayan 9-16 kanallarının 0 V'u karşılaştırıcı UV'yi (FAULT_2UV) kilitliyor,
# unlatched moda arıza varken geçilince bu bitler birbirini "analog die arızası"
# sayıp hiç temizlenmiyor ve yazmalar etkisiz kalıyor (7.3.12.4.1).
# Bu yüzden: kilitli (latched) arıza, karşılaştırıcılar açık, eşikler Ayarlar'dan.
DEVCONFIG_VALUE = 0x10

# FAULT_SUM bitleri (veri sayfası; TI E2E'de UV=bit15, OV=bit14 doğrulandı)
FAULT_SUM_BITS = {
    15: ("UV", "Hücre düşük gerilim (ADC)"),
    14: ("OV", "Hücre yüksek gerilim (ADC)"),
    13: ("AUXUV", "AUX düşük gerilim"),
    12: ("AUXOV", "AUX yüksek gerilim"),
    11: ("CMPUV", "Karşılaştırıcı düşük gerilim"),
    10: ("CMPOV", "Karşılaştırıcı yüksek gerilim"),
    9: ("COMM", "Haberleşme arızası"),
    8: ("SYS", "Sistem arızası (reset sonrası da set olur)"),
    7: ("CHIP", "Çip arızası (çoğunlukla kullanıcı EEPROM checksum)"),
    6: ("GPI", "GPIO giriş arızası"),
}

# FAULT_SUM biti -> ayrıntı kaydı (adres, bayt sayısı, hücre maskesi mi)
FAULT_DETAIL_REGS = {
    15: (REG_FAULT_UV, 2, True),
    14: (REG_FAULT_OV, 2, True),
    13: (REG_FAULT_AUX, 2, False),
    12: (REG_FAULT_AUX, 2, False),
    11: (REG_FAULT_2UV, 2, True),
    10: (REG_FAULT_2OV, 2, True),
    9: (REG_FAULT_COM, 2, False),
    8: (REG_FAULT_SYS, 1, False),
    7: (REG_FAULT_DEV, 2, False),
    6: (REG_FAULT_GPI, 1, False),
}


# Ayrıntı kayıtlarının bitleri (veri sayfası 7.6.3.37, 7.6.3.38)
FAULT_SYS_BITS = {
    7: "SYS_RESET (reset/uyanma sonrası, normal)",
    6: "COMM_TIMEOUT (haberleşme zaman aşımı)",
    5: "VDIG_WAKE_FAULT",
    4: "INT_TEMP_FAULT (iç sıcaklık)",
    3: "VDIG_FAULT",
    2: "VM_FAULT",
    1: "VP_FAULT",
    0: "VP_CLAMP",
}
FAULT_DEV_BITS = {
    15: "USER_CKSUM_ERR (kullanıcı kayıt checksum'ı uyuşmuyor)",
    14: "FACT_CKSUM_ERR (fabrika checksum'ı)",
    13: "ANALOG_FAULT_ERR",
    12: "HREF_FAULT",
    11: "HREF_GND_FAULT",
    4: "ADC_CAL_ERR",
    3: "USER_ECC_COR",
    2: "USER_ECC_ERR",
    1: "FACT_ECC_COR",
    0: "FACT_ECC_ERR",
}


# Temizlemeden sonra kalan FAULT_SYS bitleri için kullanıcıya açıklama
FAULT_SYS_HINTS = {
    0: ("VP_CLAMP süreklidir: VP regülatörü 5.3 V'u tutamıyor ve NPN transistör tabanını "
        "sonuna kadar sürüyor (veri sayfası 7.6.3.37). Yazılımla temizlenmez. Kontrol: EVM "
        "beslemesi TOP/BAT16 (J1) paketin + ucuna bağlı mı, kullanılmayan BAT9-16 girişleri "
        "hücre 8'in + ucuna kısa devre mi (SLUUBA7). Bu arıza varken karşılaştırıcılar "
        "güvenilir olmayabilir (7.3.12.4.1)."),
    1: "VP_FAULT: VP beslemesi analog kısımda arızalı görülüyor.",
    2: "VM_FAULT: VM (negatif yardımcı besleme) arızası.",
    3: "VDIG_FAULT: VDIG beslemesi arızası.",
}


def fault_sys_hints(value: int, aux_open_v: Optional[float] = None) -> List[str]:
    """Kalıcı FAULT_SYS bitleri için açıklamalar. aux_open_v: NTC'siz (VP'ye çekili) AUX
    girişlerinin ortalaması; bu girişler VP'yi yaklaşık olarak gösterir (ADC tavanı 5.0 V)."""
    out = [FAULT_SYS_HINTS[b] for b in sorted(FAULT_SYS_HINTS) if value & (1 << b)]
    if value & 0x01 and aux_open_v is not None and aux_open_v < 4.995:
        out.append(f"Boştaki AUX girişleri {aux_open_v:.2f} V okuyor; VP 5.1-5.5 V olsaydı ADC tavanında "
                   f"(5.00 V) olurdu, yani VP ≈ {aux_open_v:.2f} V (tahmin).")
    return out


def decode_bits(value: int, names: dict) -> str:
    out = [names.get(b, f"bit{b}") for b in sorted(names, reverse=True) if value & (1 << b)]
    rest = value & ~sum(1 << b for b in names)
    if rest:
        out.append(f"tanımsız 0x{rest:X}")
    return ", ".join(out) or "-"


def comp_uv_code(v: float) -> int:
    """Karşılaştırıcı UV eşiği [V] -> COMP_UV kayıt değeri (25 mV adım, 0.7-3.875 V)."""
    n = max(0, min(127, round((v - 0.7) / 0.025)))
    return n << 1


def comp_ov_code(v: float) -> int:
    """Karşılaştırıcı OV eşiği [V] -> COMP_OV kayıt değeri (25 mV adım, 2.0-5.175 V)."""
    n = max(0, min(127, round((v - 2.0) / 0.025)))
    return n << 1


def comp_uv_volts(code: int) -> float:
    return 0.7 + 0.025 * (code >> 1)


def comp_ov_volts(code: int) -> float:
    return 2.0 + 0.025 * (code >> 1)


def decode_fault_sum(fs: int) -> List[str]:
    """FAULT_SUM değerini okunur kısa açıklamalara çevir."""
    out = []
    for bit in sorted(FAULT_SUM_BITS, reverse=True):
        if fs & (1 << bit):
            short, desc = FAULT_SUM_BITS[bit]
            out.append(f"{short}: {desc}")
    rest = fs & 0x003F
    if rest:
        out.append(f"ayrılmış bitler 0x{rest:02X}")
    return out


def cells_from_mask(mask: int) -> str:
    """bit i = kanal i+1  ->  'H1, H9, H10'"""
    return ", ".join(f"H{i + 1}" for i in range(16) if mask & (1 << i)) or "-"

ADC_FULL_SCALE_V = 5.0  # 2 x VREF(2.5 V) / 65535 LSB
CHANNELS_MODULE = 0x02  # CHANNELS bit1: VMODULE (en son raporlanır), V = ADC x 25
VMODULE_SCALE = 25.0


def check_unused_inputs(cells16: List[float], n_cells: int, vmodule: float) -> List[str]:
    """16 kanal + VMODULE ölçümünden kablolama yorumu (tanı aracı için)."""
    out = []
    unused = cells16[n_cells:]
    if unused:
        vmax = max(abs(v) for v in unused)
        if vmax < 0.05:
            out.append(f"Kullanılmayan H{n_cells + 1}-H16 ≤ {vmax * 1000:.0f} mV: üst hücreye kısa devre (doğru).")
        else:
            out.append(f"Kullanılmayan girişlerde gerilim var (en çok {vmax:.3f} V): boşta ya da başka "
                       f"bir yere bağlı olabilir; H{n_cells + 1}-H16 hücre {n_cells}'in + ucuna kısa devre edilmeli.")
    s = sum(cells16[:n_cells])
    if abs(vmodule - s) <= 0.8:
        out.append(f"VMODULE (TOP) {vmodule:.2f} V ≈ hücre toplamı {s:.2f} V: TOP paketin + ucuna bağlı.")
    else:
        out.append(f"VMODULE (TOP) {vmodule:.2f} V, hücre toplamı {s:.2f} V: TOP bağlantısını kontrol edin.")
    return out


def crc16_ibm(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _append_crc(body: bytes) -> bytes:
    c = crc16_ibm(body)
    return body + bytes([c & 0xFF, c >> 8])


def command_frame(req_type: int, reg: int, data: bytes, dev: int = 0) -> bytes:
    n = len(data)
    if n > 8 or n == 7:
        raise ValueError("veri 0-6 veya 8 bayt olmalı")
    size = 7 if n == 8 else n
    wide = reg > 0xFF
    hdr = 0x80 | req_type | (0x08 if wide else 0) | size
    body = bytearray([hdr])
    if req_type not in (ALL_R, ALL_NR):
        body.append(dev & 0xFF)
    body += bytes([reg >> 8, reg & 0xFF]) if wide else bytes([reg])
    body += data
    return _append_crc(bytes(body))


def write_reg(dev: int, reg: int, value: int, nbytes: int, broadcast: bool = False) -> bytes:
    data = value.to_bytes(nbytes, "big")
    return command_frame(ALL_NR if broadcast else SGL_NR, reg, data, dev)


def read_reg(dev: int, reg: int, nbytes: int) -> bytes:
    return command_frame(SGL_R, reg, bytes([nbytes - 1]), dev)


def sample_command(dev: int = 0) -> bytes:
    """Senkron örnekle ve seçili kanalları gönder."""
    return command_frame(SGL_R, REG_CMD, bytes([0x00 | (dev & 0x1F)]), dev)


def parse_response(buf: bytes) -> Tuple[Optional[bytes], int]:
    """(veri, tüketilen bayt) döndürür. Yetersiz veri: (None, 0). CRC hatası: ValueError."""
    if not buf:
        return None, 0
    hdr = buf[0]
    if hdr & 0x80:
        raise ValueError(f"Yanıt başlığı beklenirken komut baytı geldi: 0x{hdr:02X}")
    n = (hdr & 0x7F) + 1
    total = 1 + n + 2
    if len(buf) < total:
        return None, 0
    body, crc = buf[: 1 + n], buf[1 + n: total]
    c = crc16_ibm(body)
    if crc != bytes([c & 0xFF, c >> 8]):
        raise ValueError("bq76PL455 yanıtında CRC hatası")
    return bytes(body[1:]), total


def find_response(buf: bytes, expect_len: Optional[int] = None):
    """Tampon içinde CRC'si doğru ilk yanıt çerçevesini arar (önündeki yankı/çöp
    baytlar atlanır). Dönüş: (veri, bitiş_indeksi, atlanan_bayt) ya da None."""
    for off in range(len(buf)):
        hdr = buf[off]
        if hdr & 0x80:
            continue
        n = (hdr & 0x7F) + 1
        if expect_len is not None and n != expect_len:
            continue
        end = off + 1 + n + 2
        if end > len(buf):
            continue
        c = crc16_ibm(buf[off: off + 1 + n])
        if buf[end - 2: end] == bytes([c & 0xFF, c >> 8]):
            return bytes(buf[off + 1: off + 1 + n]), end, off
    return None


def channels_value(n_cells: int, n_aux: int) -> int:
    """CHANNELS kaydı: hücre 1..n (bit16..), AUX0..m-1 (bit8..)."""
    cells = (1 << n_cells) - 1
    aux = (1 << n_aux) - 1
    return (cells << 16) | (aux << 8)


def decode_samples(data: bytes, n_cells: int, n_aux: int) -> Tuple[List[float], List[float]]:
    """Yanıt sırası: en yüksek hücreden hücre 1'e, sonra AUX(m-1)..AUX0.
    Dönüş: (hücre gerilimleri [hücre1..n], AUX gerilimleri [AUX0..m-1])."""
    need = 2 * (n_cells + n_aux)
    if len(data) < need:
        raise ValueError(f"Örnek verisi kısa: {len(data)} < {need} bayt")
    vals = [int.from_bytes(data[2 * i: 2 * i + 2], "big") * ADC_FULL_SCALE_V / 65535.0
            for i in range(n_cells + n_aux)]
    cells = list(reversed(vals[:n_cells]))
    aux = list(reversed(vals[n_cells:]))
    return cells, aux


def ntc_temperature(v_aux: float, v_ref: float, r_pullup: float, r25: float, beta: float) -> float:
    """Üstte pull-up direnç, altta NTC olan bölücüden sıcaklık [°C]. Açık/kısa devrede NaN."""
    import math
    if v_aux <= 0.02 * v_ref or v_aux >= 0.98 * v_ref:
        return float("nan")
    r_ntc = r_pullup * v_aux / (v_ref - v_aux)
    inv_t = 1.0 / 298.15 + math.log(r_ntc / r25) / beta
    return 1.0 / inv_t - 273.15


def ntc_voltage(t_c: float, v_ref: float, r_pullup: float, r25: float, beta: float) -> float:
    """ntc_temperature'ın tersi (emülatör için)."""
    import math
    r = r25 * math.exp(beta * (1.0 / (t_c + 273.15) - 1.0 / 298.15))
    return v_ref * r / (r + r_pullup)
