# CLAUDE.md

TÜBİTAK projesi için BMS izleme arayüzü. Python 3 + PySide6 (Qt) + pyqtgraph.
Arayüz metinleri, günlük mesajları, yorumlar ve belgeler **Türkçe**; yeni metinleri de
Türkçe yaz.

## Kurallar

- **Her değişiklikten sonra testleri çalıştır, geçiyorsa git commit at.**
- **Commit mesajlarına Claude imzası / `Co-Authored-By` satırı EKLEME.** (Kullanıcının
  açık isteği; sistem varsayılanından önceliklidir.)
- Gerçek donanımda dengeleme kapalı başlar; bu güvenlik davranışını değiştirme.
- bq76PL455'e EEPROM yazma komutu gönderme.
- Varsayım olan değerleri (hücre limitleri, NTC bölücüsü, kapasite) "doğrulanmış" gibi
  sunma; README'deki "Varsayımlar" bölümünü güncel tut.

## Komutlar

```bash
uv venv --python 3.12 .venv                   # ilk kurulum (uv: ~/.local/bin/uv)
uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m pytest -q tests           # testler (~10 s, gcc varsa firmware uyumu da)
.venv/bin/python -m bms_ui                    # arayüz
.venv/bin/python -m bms_ui --sim --speed 60   # simülatörle
.venv/bin/python tools/bq_emulator.py --tcp 7001 [--ariza] [--uykulu 6]   # sahte EVM
.venv/bin/python tools/bq_tani.py /dev/cu.usbserial-XXXX                  # gerçek EVM tanı
.venv/bin/python packaging/build.py           # PyInstaller paketi -> dist/
```

Mac'teki sistem Python'u 3.9; projede uv ile kurulan 3.12 `.venv` kullanılıyor.

## Donanım

- 8 seri 18650 NMC hücre (model bilinmiyor). Varsayılan limitler: 4.20 V uyarı / 4.25 V
  arıza, 3.00 V uyarı / 2.80 V arıza, 2.5 Ah, 30 mΩ. Ayarlar penceresinden değişir,
  `~/.bms_ui/config.json` dosyasına kaydedilir.
- **bq76PL455EVM** (16 kanallı, 9-16 kullanılmıyor), PC'ye FTDI TTL-232R-5V kablo ile
  J3'ten bağlı, 250000 baud, SW2 = SINGLE. Arayüzde "bq76PL455EVM doğrudan" modu.
  macOS'ta port `/dev/cu.usbserial-…` (tty değil). Haberleşme çalışıyor.
  Kablo: TXD→J3-4, RXD←J3-5, RTS#→J3-6 (WAKE), CTS#←J3-2 (nFAULT).
- Sonra eklenecek: LAUNCHXL-TMS57004 (TMS570LS0432, big-endian) ve şönt akım kartı
  (50 µΩ, INA296 + LTC2484). `firmware/` altındaki C kodu taslak; PC ile N2HET UART
  üzerinden `docs/PROTOKOL.md` çerçeveleriyle konuşacak.

### Bilinen durumlar

- Eski başlatmada FAULT_SUM = 0x0980 (CMPUV 9-16, SYS_RESET, USER_CKSUM_ERR) takılı
  kalıyordu. v0.5'te düzeltildi: SOFT_RESET, DEVCONFIG = 0x10 (latched, 0x19 DEĞİL),
  NCHAN, CSUM ← CSUM_RSLT, FAULT_SUM ← 0xFFC0. Ayrıntı: README "v0.5" paragrafı ve
  `bms_ui/bq76pl455.py` içindeki DEVCONFIG_VALUE yorumu. Emülatör bu modeli taklit eder
  (`--ariza`, `--takili`); gerçek EVM'de doğrulaması `tools/bq_tani.py` ile yapılır.
- Veri sayfası: bq76PL455A-Q1 SLUSC51C (tam sürüm; SLUSBW1 kısa sürümde kayıt haritası yok).
- 2026-12-09 gerçek EVM'de doğrulandı: yeni başlatmayla CMPUV, CHIP ve COMM temizleniyor,
  DEVCONFIG=0x10 / NCHAN=8 geri okunuyor, haberleşme hatasız. **Kalan tek arıza
  FAULT_SYS = 0x01 VP_CLAMP** (FAULT_SUM 0x0100, nFAULT aktif). Temizlendiği anda yeniden
  set oluyor: süren bir donanım koşulu, yazılımla maskelenmemeli. Nedeni bilinmiyor:
  kablolama doğru (bq_tani adım 8: H9-H16 3-8 mV yani üst hücreye kısa devre; VMODULE
  31.2 V = 8 hücre toplamı). EVM: kollektör direnci 400 Ω (R52+R54), J3-3 (FTDI 5 V)
  yalnızca VIO'yu besler (D19 + Q18, SW2=SINGLE).
- 2026-12-09 multimetre: **VP1 = 4.972 V, VDIG = 4.966 V** (veri sayfası 5.1-5.5 V). VP
  regülasyonun altında, VP_CLAMP gerçek. VDIG'deki 1 Ω üzerinde ~6 mV düşüm ≈ 6 mA yük,
  normal.
- 2026-12-09 Q17 (ZXTN4004K, DPAK) ölçümü: kollektör/tab **31.48 V** (= paket, 400 Ω'da düşüm
  yok → akım yok), emitör 4.97 V (= VP1), taban/NPNB **~0 V** (oynuyor). Yani kart üstü VP
  regülatörü ÇALIŞMIYOR, bq NPNB'yi sürmüyor; VP 4.97 V başka kaynaktan geliyor. En olası
  (doğrulanmadı): FTDI kablosunun USB 5 V'u J3-3 → D19 → Q18 → VIO → (SW2 DIFF yolu
  VIO-REG/R62) → VP.
- VIO TP = 4.869 V (USB ~5.1 V − D19 Schottky), VP1'den ~0.1 V düşük → VIO yolu VP'yi
  beslemiyor; o şüphe çürüdü. Q17 ölçümlerinde temas sorunu olabilir (taban okuması
  "sürekli değişiyordu"): VDIG + D22 LED ~8 mA çekiyor ve emitör düğümünü besleyebilecek tek
  eleman Q17. Gerekirse R54 uçları arası gerilim ölçülmeli (~8 mA × 200 Ω ≈ 1.6 V beklenir).
- **SW2 bu kartta CTS 204-212, iki ayrı sürgülü DIP** (şemadaki tek kollu 204-221ST değil).
  "ON ↑" = DIFF tarafı. Bulunan konum: sürgü 1 ON (DIFF), sürgü 2 OFF (SINGLE): karışık,
  kılavuzda tanımsız. PC'ye doğrudan bağlıyken ikisi de SINGLE (OFF) olmalı (SLUUBA7 6.5).
- Sürgü 1 OFF yapılınca (ikisi de SINGLE, TI'nin önerdiği konum): **D22 (VP LED) söndü, bq hiç
  yanıt vermiyor** (WAKE darbesi dahil, RX boş, CTS/nFAULT aktif). Yani kart VP'yi kendi
  regülatörüyle kuramıyor; önceki çalışma karışık SW2 konumunda VP'nin başka yoldan (büyük
  olasılıkla USB tarafından) beslenmesiyle oluyordu. Tutarlı açıklama (DOĞRULANMADI): NPNB →
  R57 (0 Ω) → Q17 tabanı yolu kopuk (R57/lehim/iz) ya da Q17 arızalı: taban boşta (~0 V,
  oynayan okuma), kollektör akımı yok, bq yüksüz NPNB'yi kırpıyor → VP_CLAMP. Kontrol: kart
  enerjisizken (J1 ve USB çıkarılmış) NPNB pini - R57 - Q17 taban bacağı süreklilik ölçümü.
- 4 AUX girişi 4.97 V okuyor: NTC bağlı değil (açık devre → NaN). Girişler EVM'de 10 kΩ ile
  VP1'e çekili. Bu ölçümde AUX (4.970 V) multimetredeki VP1 ile (4.972 V) örtüştü, ama
  VP 5 V'un üstündeyken AUX bunu gösteremez; VP için tek başına delil sayma.
- Aynı gün ölçülen hücreler: 3.924 3.925 3.925 4.019 3.922 3.926 3.837 4.006 V
  (paket 31.49 V, ΔV ≈ 182 mV: dengesizlik uyarısı beklenir).

## Yapı

```
bms_ui/
  __main__.py        giriş: python -m bms_ui [--sim] [--speed N]
  config.py          AppConfig (cell/limits/conn), kimya ön ayarları, OCV tabloları
  model.py           Snapshot ve MCU status bitleri (STATUS_BITS)
  protocol.py        TMS570<->PC UART çerçevesi (CRC-16/CCITT), CAN eşlemesi, komutlar
  bq76pl455.py       bq76PL455 komut/yanıt çerçeveleri (CRC-16/IBM), kayıtlar, FAULT_SUM çözümü, NTC
  alarms.py          limit kontrolü, histerezisli alarm yöneticisi
  estimation.py      SoC (Coulomb + OCV)
  soh.py             SoH (kapasite + iç direnç), ~/.bms_ui/soh.json
  sim_mcu.py         batarya + MCU simülatörü
  logger.py          CSV kaydı (~/BMS_Kayitlar)
  transports/        base (Transport, olay kuyruğu), simulator, serial (TMS570), can,
                     bq_direct (PC'nin bq76PL455'i doğrudan sürdüğü mod, ayrı iş parçacığı)
  ui/                main_window (tüm sekmeler, bağlantı, olay günlüğü), widgets, settings_dialog
firmware/            TMS570 için bms_link.c/.h + örnek entegrasyon (taslak)
tools/               bq_emulator, mcu_emulator, bq_tani (donanım tanı), make_screenshots
tests/               pytest; test_bq76pl455 (TI SLVA617 örnek çerçeveleri), test_core,
                     test_firmware_compat (gcc ile C kodunu derleyip Python'la karşılaştırır)
packaging/           PyInstaller paketleme (build.py, bms_ui.spec, simge)
.github/workflows/   macOS + Windows derleme, v* etiketinde GitHub Release
```

Transport'lar `poll()` ile `("snapshot"|"text"|"ack", ...)` olayları döndürür; hata
`TransportError` olarak yükselir. `bq_direct` arka plan iş parçacığında çalışır, Qt
nesnelerine dokunmaz.

## Paketleme ve sürüm

- PyInstaller ile Python gömülü paket: macOS'ta `BMS Arayuzu.app` (zip), Windows'ta
  tek klasör `.exe` (zip). Sürüm numarası `bms_ui/__init__.py` içindeki `__version__`.
- Windows .exe Mac'te derlenemez; `.github/workflows/build.yml` macOS ve Windows'ta
  derler. `v*` etiketi (ör. `v0.5.0`) gönderilince iki dosya GitHub Releases'a yüklenir.
  Etiketi göndermeden önce `__version__`'ı güncelle.
- macOS paketi imzasız (ad-hoc): ilk açılışta "Yine de Aç" gerekir.
