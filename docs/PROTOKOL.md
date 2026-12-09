# TMS570 ↔ PC BMS Protokolü (sürüm 1)

Bu belge, LAUNCHXL-TMS57004 üzerinde çalışan BMS yazılımının PC arayüzüne
ölçüm göndermek ve komut almak için kullandığı formatı tanımlar.
Referans kodlar:

- Python: `bms_ui/protocol.py`
- C (firmware): `firmware/bms_link.c`, `firmware/bms_link.h`
- İkisinin bayt bayt aynı çıktı verdiği `tests/test_firmware_compat.py` ile test edilir.

## Genel kurallar

- Tüm çok baytlı alanlar **küçük-uçlu (little-endian)**.
  TMS570 **big-endian** bir işlemcidir. Struct'ı `memcpy` ile göndermeyin;
  `bms_link.c` alanları bayt bayt kaydırarak yazar.
- Akım işareti: **+ şarj, − deşarj**.
- Hücre sırası: `hücre 1` = paketin en altındaki (eksi uca en yakın) hücre.

## Ölçüm içeriği

| Alan | Tip | Birim | Not |
|---|---|---|---|
| time_ms | u32 | ms | MCU açılıştan beri. Geri giderse PC "reset" kabul eder |
| n_cells | u8 | – | 1–16 |
| cell_mV[n] | u16 × n | mV | |
| n_temps | u8 | – | 0–16 |
| temp[m] | i16 × m | 0.1 °C | −32768 = sensör yok / açık devre |
| pack_mV | u32 | mV | |
| current_mA | i32 | mA | + şarj |
| balance_mask | u16 | bit | bit i = hücre i+1 dengeleniyor |
| status | u16 | bit | aşağıdaki tablo |
| soc | u16 | 0.01 % | 0xFFFF = MCU hesaplamıyor (PC tahmin eder) |

### status bitleri

| Bit | Anlam | PC'deki seviye |
|---|---|---|
| 0 | bq76PL455 haberleşme hatası | Arıza |
| 1 | nFAULT pini aktif | Arıza |
| 2 | Donanım aşırı gerilim | Arıza |
| 3 | Donanım düşük gerilim | Arıza |
| 4 | Termistör açık devre | Uyarı |
| 5 | Akım ADC (LTC2484) hatası | Arıza |
| 6 | Şarj FET/kontaktörü açık | Bilgi |
| 7 | Deşarj FET/kontaktörü açık | Bilgi |
| 8 | MCU otomatik dengeleme yapıyor | Bilgi |
| 15 | Watchdog reset sonrası | Uyarı |

## 1) UART / USB-seri çerçevesi

```
+------+------+-----+------+-----+-----+-------------+-----------+
| 0xAA | 0x55 | VER | TYPE | SEQ | LEN | PAYLOAD     | CRC16 (LE)|
+------+------+-----+------+-----+-----+-------------+-----------+
  SOF (2)       1     1      1     1     LEN (0-255)   2
```

- `VER` = 1
- `SEQ`: her ölçümde 1 artar (PC kayıp çerçeveyi sayar)
- `CRC16`: CRC-16/CCITT-FALSE (poly 0x1021, başlangıç 0xFFFF),
  `VER`'den payload sonuna kadar. Kontrol değeri: `"123456789"` → `0x29B1`
- Önerilen hız 115200 bit/s. 8 hücre + 4 sensörlük ölçüm 52 baytlık payload
  ve 60 baytlık çerçeve demektir; 5 Hz'de yaklaşık 300 B/s.

| TYPE | Yön | Payload |
|---|---|---|
| 0x01 Ölçüm | MCU → PC | yukarıdaki tablo, sırasıyla |
| 0x02 Metin | MCU → PC | UTF-8 metin (olay günlüğünde görünür) |
| 0x10 Komut | PC → MCU | `cmd (u8)` + parametreler |
| 0x7F ACK | MCU → PC | `cmd (u8)`, `sonuç (u8)` (0 = başarılı) |

## 2) CAN eşlemesi (klasik CAN, 11-bit ID, 500 kbit/s önerilir)

Varsayılan taban ID `BASE = 0x100` (arayüzde değiştirilebilir).

| ID | İçerik (8 bayt) |
|---|---|
| BASE+0 … +3 | Hücre gerilimleri, mesaj başına 4 hücre (u16 mV) |
| BASE+4 … +7 | Sıcaklıklar, mesaj başına 4 kanal (i16, 0.1 °C) |
| BASE+8 | pack_mV (u32) + current_mA (i32) |
| BASE+10 | time_ms (u32) + seq (u8) + 3 bayt rezerv |
| BASE+9 | balance_mask (u16) + status (u16) + soc (u16) + n_cells (u8) + n_temps (u8). **En son gönderilir**, PC ölçümü bununla tamamlar |
| BASE+0x10 | PC → MCU komut: bayt0 = cmd, kalan = parametre |
| BASE+0x11 | MCU → PC ACK: bayt0 = cmd, bayt1 = sonuç |

8 hücre + 4 sensörde ölçüm başına 6 mesaj gider. 5 Hz'de bu 30 mesaj/s eder
ve 500 kbit/s hattın %0.5'inden azını kullanır.

## Komutlar

| Kod | Ad | Parametre |
|---|---|---|
| 0x01 | PING | – |
| 0x02 | Manuel dengeleme maskesi | u16 mask (otomatiği kapatır) |
| 0x03 | Otomatik dengeleme | u8 açık/kapalı, u16 eşik mV |
| 0x04 | Ölçüm periyodu | u16 ms (50–5000) |
| 0x05 | Kilitli arızaları temizle | – |

## Fiziksel yol: hangisi?

LAUNCHXL-TMS57004'teki tek SCI/LIN birimi, TI SLVA635 bağlantısına göre
bq76PL455EVM'e gider. PC için önerilen yol **N2HET ile yazılımsal UART**:

- LaunchPad'de R8 ve R9 sökülür. J4-1 (N2HET[0], TX) U2 pin 39'a, J4-2
  (N2HET[2], RX) U2 pin 38'e bağlanır. U2, LaunchPad'in kendi USB-seri
  (XDS100) çipidir. Bu bilgi TI E2E'den alındı; uygulamadan önce kart şemasından
  doğrulayın.
- PC'de ek donanım gerekmez. Arayüzün **Seri port** modunda "XDS100 class USB
  Serial Port" COM portu seçilir. TI'nin aynı kartlarla yaptığı TIDM-TMS570BMS
  referans tasarımı da PC ile N2HET UART üzerinden konuşur.
- Hız: 115200 baud fazlasıyla yeterli. 5 Hz'de yaklaşık 300 B/s gerekir.

**CAN** (DCAN1 + USB-CAN adaptörü) eşlemesi, ileride araç benzeri bir senaryo
için tanımlı tutuluyor.

**TMS570'siz geçiş dönemi:** Arayüzün **bq76PL455EVM doğrudan** modu, EVM'in
J3 konnektörüne takılı FTDI TTL-232R-5V kablosuyla bq76PL455'in kendi komut
protokolünü konuşur (250 kbaud, `bms_ui/bq76pl455.py`). Bu modda akım ölçülmez.
