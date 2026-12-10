# BMS İzleme Arayüzü (v0.5.0)

8 seri Li-ion hücreli test düzeneği için PC arayüzü:
**TI bq76PL455EVM** (hücre gerilimi, sıcaklık, dengeleme) + **LAUNCHXL-TMS57004**
(Hercules MCU) + **şönt akım kartı** (INA296 + LTC2484).

Donanım bağlı değilken de **simülatörle** çalışır. Böylece arayüz, alarmlar ve
kayıt şimdiden denenebilir. Firmware hazır olunca aynı arayüz seri port veya CAN
üzerinden gerçek veriyi gösterir.

![Ana ekran](screenshots/01_ana_ekran.png)

## Neler var?

| Özellik | Açıklama |
|---|---|
| Hücre gerilimleri | 8 hücre (1–16 arası ayarlanabilir) için çubuk gösterge, limit çizgileri, en düşük ▼ / en yüksek ▲ hücre, en düşük hücreye göre fark (mV) |
| Paket özeti | Paket gerilimi, akım (± yön, C-oranı), güç, ΔV, sıcaklık min/maks |
| SoC | MCU gönderirse onun değeri, göndermezse PC'de Coulomb sayımı + OCV tablosu ile tahmin. Şarj/deşarj Ah sayaçları |
| SoH (sağlık durumu) | Hücre başına **kapasite SoH** (iki dinlenme noktası arasında sayılan Ah / OCV'den bulunan ΔSoC) ve **direnç SoH** (akım basamaklarında ΔV/ΔI ile iç direnç). Paket SoH'u en zayıf hücreye göre verilir. Eşdeğer tam döngü sayısı, %80 ömür sonu alarmı. Gerçek donanımda veriler `~/.bms_ui/soh.json` dosyasına kaydedilir ve sonraki oturumda devam eder |
| Sıcaklıklar | bq76PL455 AUX girişleri. Açık devre sensör ayrıca gösterilir |
| Dengeleme | Hangi hücrenin dengelendiği (mavi çerçeve). Otomatik mod (MCU karar verir, eşik mV) veya manuel hücre seçimi. Komutlar MCU'ya gider, ACK olay günlüğünde görünür |
| Alarmlar | Aşırı/düşük gerilim, dengesizlik, aşırı/düşük sıcaklık, şarj/deşarj aşırı akım, haberleşme kopması, MCU durum bitleri. Uyarı ve arıza olmak üzere iki seviye var. Kararsız değerlerde alarm sürekli açılıp kapanmasın diye gecikme uygulanır |
| Grafikler | Hücre gerilimleri, akım + paket gerilimi, sıcaklık, SoC. Zaman penceresi 1 dk ile tümü arasında seçilebilir. Fareyle yakınlaştırma yapılabilir |
| CSV kaydı | Tek tuşla. `;` ayraçlı, Excel'de Türkçe karakterler doğru görünür. Varsayılan klasör `~/BMS_Kayitlar` |
| Ayarlar | Hücre kimyası (NMC/NCA/LFP ön ayarları), kapasite, iç direnç, tüm limitler. `~/.bms_ui/config.json` dosyasına kaydedilir |
| Bağlantı | Simülatör, seri port (TMS570, UART/USB), CAN (PCAN, CANable/slcan, gs_usb, Kvaser, IXXAT, socketcan) veya **bq76PL455EVM doğrudan** (FTDI kablo, TMS570'siz) |
| Simülatör | Eşdeğer devre hücre modeli + termal model. Bekleme, 1C deşarj, CC-CV şarj, sürüş benzeri darbeli yük ve şarj/deşarj döngüsü profilleri. 1x ile 120x arası hız. Arıza enjeksiyonu: ısınma, sensör kopması, haberleşme kesintisi, iç sızıntı, ADC hatası. H4 hücresi yaşlanmış olarak modellenir (%85 kapasite, 1.6x iç direnç) |

## Kurulum ve çalıştırma

### Hazır uygulama (önerilen, Python gerekmez)

Uygulama Python ve tüm kütüphaneler içine gömülü olarak paketlenir. Kurulum,
internet ya da terminal gerekmez. Dosyalar GitHub **Releases** sayfasındadır.

**macOS (Apple Silicon):**
1. `BMS_Arayuzu_Mac_vX.Y.Z.zip` dosyasına çift tıklayın, çıkan `BMS Arayuzu.app`'i
   **Uygulamalar** klasörüne sürükleyin.
2. Çift tıklayın. macOS "Apple doğrulayamadı" derse **Bitti**'ye basın, sonra
   **Sistem Ayarları > Gizlilik ve Güvenlik** sayfasının altındaki **Yine de Aç**
   düğmesine basın (yalnızca ilk seferde; paket Apple geliştirici imzası taşımıyor).

**Windows 10/11 (64 bit):**
1. `BMS_Arayuzu_Windows_vX.Y.Z.exe` dosyasını indirip çift tıklayın.
2. SmartScreen "Windows bilgisayarınızı korudu" derse **Ek bilgi > Yine de çalıştır**.
   Tek dosyadır; açılışta kendini geçici klasöre açtığı için ilk açılış birkaç saniye sürer.
3. FTDI kablosu için sürücü gerekirse Windows Update kurar (ya da ftdichip.com VCP sürücüsü).

Uygulama **bq76PL455EVM doğrudan** modunda açılır ve FTDI kablonun portunu
(macOS'ta `/dev/cu.usbserial-...`, Windows'ta FTDI olan `COMx`) kendisi seçer:
kabloyu takıp **Bağlan**'a basmanız yeterli.

**Paketi yeniden üretmek:** `python packaging/build.py` (PyInstaller; macOS paketi
yalnızca macOS'ta, Windows paketi yalnızca Windows'ta derlenir). Her `v*` sürüm
etiketinde GitHub Actions iki paketi de derleyip Releases'a yükler
(`.github/workflows/build.yml`):

```bash
git tag v0.5.0 && git push origin v0.5.0
```

### Diğer yollar

Python 3.9 veya daha yeni bir sürüm gerekir.

**Windows (kaynaktan):** `calistir_windows.bat` dosyasına çift tıklayın. İlk çalıştırmada
gerekli paketleri kendisi kurar (internet gerekir, birkaç dakika sürer).

**Linux / macOS:**
```bash
./calistir_linux_mac.sh
```

**Elle kurmak isterseniz:**
```bash
pip install -r requirements.txt
python -m bms_ui            # arayüzü aç
python -m bms_ui --sim      # simülatörle hemen bağlan
```

Arayüz açılınca **Bağlantı: Simülatör → Bağlan** demeniz yeterli. Simülatör
panelinden profili (ör. "CC-CV şarj") ve hızı (ör. 60x) değiştirip dengelemeyi
ve alarmları izleyebilirsiniz.

## SoH nasıl ölçülür?

- **İç direnç** kendiliğinden ölçülür: yük aniden değiştiğinde (ör. döngü cihazı
  akımı açıp kapattığında) her hücrenin gerilim sıçraması akım değişimine bölünür.
  Ölçüm aralığının kısa olması gerekir (≤ 1 s). Simülatörde 1x–5x hızda çalışır.
- **Kapasite** için paket önce dinlenmeli (varsayılan 120 s, gerçek hücrede
  30–60 dk daha doğru), sonra en az %25 SoC değişecek kadar şarj ya da deşarj
  edilmeli, ardından yine dinlenmeli. Döngü cihazının "şarj → bekle → deşarj → bekle"
  programı bunun için ideal. Simülatörde **Şarj/deşarj döngüsü** profili bunu yapar.
- Sonuç **nominal kapasiteye göre** hesaplanır. Hücre veri sayfası gelince
  Ayarlar'dan kapasite ve R0 değerini düzeltin. Yeni paket takınca SoH sekmesindeki
  **SoH verisini sıfırla** düğmesine basın.
- Kısıtlar: LFP'nin düz OCV eğrisinde kapasite yöntemi zayıftır. Dengeleme
  akımı hücre başına kapasite tahminini birkaç % saptırabilir. Bu yöntemler
  başlangıç için uygun; raporda geçen EKF tabanlı yöntemler sonraki adım olabilir.

## Gerçek donanıma bağlanma

### A) Hemen: bq76PL455EVM doğrudan (TMS570 gerekmez)

v0.4 ile: bağlanırken cihaz yanıt vermezse 3 kez, her seferinde daha uzun
bekleyerek uyandırılır. FAULT_SUM değiştiğinde olay günlüğüne bitlerin anlamı
(UV, OV, CMPUV, SYS, CHIP ...) ve ilgili ayrıntı kaydı yazılır (ör. karşılaştırıcı
düşük gerilim hangi kanallarda, FAULT_SYS / FAULT_DEV bit adları).

**v0.5: FAULT_SUM 0x0980 (CMPUV + SYS + CHIP) düzeltmesi.** Nedeni (veri sayfası
SLUSC51C 7.3.12): açılışta NCHAN = 16 iken kullanılmayan 9-16 kanalları 0 V okur ve
karşılaştırıcı UV'yi (FAULT_2UV) kilitler; TI örneğindeki DEVCONFIG = 0x19 ise
arızalar varken *unlatched* moda geçer. Bu modda FAULT_2UV bitleri birbirini
"analog arıza" sayıp hiç temizlenmez ve temizleme yazmaları etkisiz kalır. CHIP,
yapılandırma yazmalarının kullanıcı checksum'ını (CSUM) bozmasından gelir; MASK_DEV
yalnızca yenisini engeller. Bağlanırken artık:
1. SOFT_RESET (önceki oturumdan takılı kalmış durumu siler, güç kesilmez),
2. DEVCONFIG = 0x10 (kilitli arıza, karşılaştırıcılar açık), otomatik adresleme,
3. MASK_DEV, NCHAN = hücre sayısı, kanal/örnekleme ayarları, karşılaştırıcı eşikleri
   (COMP_UV/OV = Ayarlar'daki arıza limitleri, 2.80 V / 4.25 V),
4. CSUM ← CSUM_RSLT (yalnızca RAM; EEPROM'a yazılmaz), FAULT_SUM ← 0xFFC0, STATUS ← 0x38,
5. DEVCONFIG/NCHAN/eşikler geri okunup günlüğe yazılır.

**Arızaları temizle** düğmesi 4. adımı tekrarlar. Temizlemeden sonra kalan arıza
gerçek bir koşuldur (ör. bir hücre karşılaştırıcı eşiğinin altında). TI EVM kılavuzu
(SLUUBA7) kullanılmayan hücre girişlerinin (9-16) kablo demetinde en üst hücre
bağlantısına (hücre 8'in + ucu) kısa devre edilmesini ister; bu yapılmamışsa
yapılması önerilir.

**Gerçek EVM'de sonuç (v0.5):** CMPUV, CHIP ve COMM temizleniyor. Kalan tek arıza
FAULT_SYS **VP_CLAMP** (FAULT_SUM 0x0100): VP regülatörünün transistör tabanı (NPNB)
kırpılıyor. Temizlendiği anda yeniden set olduğu için süren bir donanım koşuludur;
yazılımla maskelenmez, olay günlüğü açıklamasıyla yazar. Kablolama doğrulandı
(`tools/bq_tani.py` adım 8: kullanılmayan H9-H16 girişleri üst hücreye kısa devre, TOP
paketin + ucunda). Multimetre: **TP VP1 = 4.972 V, VDIG = 4.966 V**; VP, veri sayfasındaki
5.1-5.5 V aralığının altında, yani VP_CLAMP gerçek bir besleme durumunu bildiriyor.
Sıradaki ölçüm: Q17 kollektörü ve tabanı (NPNB).

Açık/kısa devre sıcaklık girişleri gerilimleriyle birlikte
günlüğe yazılır (AUX girişleri EVM'de 10 kΩ ile ~5.3 V'a çekili, NTC yokken ~4.97 V
okunur). Emülatörde: `python tools/bq_emulator.py --ariza --uykulu 6` (açılış
durumu) veya `--takili` (eski başlatmayla takılı kalmış cihaz).

TI GUI'sini kullanırken taktığınız FTDI TTL-232R-5V kablosunu EVM'in J3
konnektörüne takın (SW2 = SINGLE). Arayüzde **Bağlantı: bq76PL455EVM doğrudan**
seçin, kablonun COM portunu ve 250000 baud'u seçip bağlanın.

- Arayüz cihazı TI'nin SLVA617 notundaki değerlerle yapılandırır (adresleme,
  hücre/AUX kanalları, örnekleme). Sonra periyodik olarak örnekletir.
- Dengeleme güvenlik için kapalı başlar. Açtığınızda kararı PC verir ve
  bq76PL455'in CBENBL kaydına yazar. Bağlantı kesilince dengeleme kapatılır.
- **Akım ölçülmez**, çünkü akım kartı TMS570'e bağlanacak. SoC yalnızca dinlenme
  OCV'sinden tahmin edilir, SoH hesaplanamaz.
- Sıcaklıklar AUX gerilimlerinden NTC formülüyle hesaplanır. Varsayılan değerler
  10 kΩ pull-up, 10 kΩ NTC (Murata NXFT15XH103FA2B100), B = 3380 ve 4.97 V
  (bu EVM'de ölçülen VP1). Bunlar **Ayarlar**'dan değiştirilebilir;
  EVM şemasından doğrulayın.
- Komut çerçeveleri ve CRC, TI SLVA617'deki örnek çerçevelerle bayt bayt
  aynı (`tests/test_bq76pl455.py`). Kod henüz gerçek EVM'de denenmedi; ilk
  denemede **Olay günlüğü** sekmesindeki mesajlara bakın.
- Donanımsız deneme: `python tools/bq_emulator.py --tcp 7001`, port olarak
  `socket://localhost:7001`.
- **Bağlanmazsa:** `python tools/bq_tani.py PORT` komutunu çalıştırın. Araç adım
  adım dener ve her adımda ham baytları yazar; çıktının tamamını paylaşın.
- **macOS:** Port olarak `/dev/cu.usbserial-…` seçin, `/dev/tty.…` değil.
- "TMS570 seri port" modu yalnızca TMS570 firmware'i `bms_link` çerçevelerini
  gönderdiğinde çalışır. EVM'e doğrudan bağlıyken bu modu seçerseniz arayüz
  birkaç saniye sonra sizi uyarır.

### B) Son hali: TMS570 üzerinden (önerilen yol N2HET UART)

1. TMS570 firmware'ine `firmware/bms_link.c` ve `bms_link.h` dosyalarını ekleyin.
   Örnek entegrasyon `firmware/bms_link_example.c` dosyasında.
2. LaunchPad'deki tek SCI bq76PL455'e gidiyor. PC için N2HET ile yazılımsal UART
   açılıp LaunchPad'in kendi USB-seri çipine bağlanır (R8/R9 sökülür, J4-1 → U2 pin 39,
   J4-2 → U2 pin 38). Ayrıntılar `docs/PROTOKOL.md` içinde.
3. Arayüzde **Seri port** modunu seçin ve LaunchPad'in COM portuyla bağlanın. CAN
   modu ileride kullanılmak üzere hazır duruyor.

### Donanım gelmeden seri/CAN yolunu test etmek

`tools/mcu_emulator.py`, simüle MCU verisini gerçek bir yoldan yollar:

```bash
python tools/mcu_emulator.py --tcp 7000
# Arayüzde: Bağlantı = Seri port, Port = socket://localhost:7000
```
Sanal COM çifti (Windows'ta com0com) ile `--serial COM11`, CAN ile
`--can pcan PCAN_USBBUS1` de kullanılabilir.

## Varsayımlar (doğrulanması gerekenler)

- **Hücreler 18650 ve büyük ihtimalle NMC, ama model bilinmiyor.** Varsayılan
  değerler genel bir NMC 18650 hücresine göre: 2.5 Ah, 4.20 V uyarı / 4.25 V arıza, 3.00 V uyarı /
  2.80 V arıza, 30 mΩ. Hücrenin veri sayfası gelince **⚙ Ayarlar** penceresinden
  güncelleyin. OCV–SoC tabloları da tipik değerler. Gerçek hücre için döngü
  cihazıyla ölçülmüş bir tablo kullanmak SoC tahminini çok iyileştirir.
- **Sıcaklık sensörü sayısı** 8 (hücre başına bir NTC, EVM J2 AUX0-AUX7; ayarlanabilir).
- **Akım kartı:** Şönt Ohmite SH6918F700APEP, 50 µΩ ±%1 (şemada "700A").
  INA296A2 kazancı 20 V/V, ADA4528 tampon olarak bağlı. Bu yüzden çıkış yalnızca
  **1 mV/A** oluyor; birkaç amperlik test akımlarında sıfır-akım ofseti önemli,
  akım yokken kalibrasyon yapılmalı. INA296 referansı ile LTC2484 referans
  gerilimi henüz ölçülmedi.
- **bq doğrudan mod:** Termistör bölücüsü: 10 kΩ pull-up EVM kılavuzundan (VP1'e),
  bölücü gerilimi 4.97 V bu EVM'de multimetreyle ölçülen VP1, B = 3380 Murata
  NXFT15XH103FA2B100 sensöründen. Gerçek sensörle okunan sıcaklık henüz bir
  referans termometreyle karşılaştırılmadı. CBCONFIG (dengeleme zamanlayıcısı)
  varsayılanları EVM'de doğrulanmalı.
- Simülatördeki pasif dengeleme akımı 100 mA olarak alındı, gerçek EVM
  direncine göre farklı olabilir.

## Klasör yapısı

```
BMS_UI/
├── bms_ui/                 Python paketi
│   ├── __main__.py         giriş noktası (python -m bms_ui)
│   ├── protocol.py         UART çerçevesi, CRC16, CAN eşlemesi
│   ├── model.py            ölçüm veri yapısı, MCU durum bitleri
│   ├── config.py           ayarlar, kimya ön ayarları, OCV tabloları
│   ├── alarms.py           limit kontrolü ve alarm yönetimi
│   ├── estimation.py       SoC tahmini (Coulomb + OCV)
│   ├── soh.py              SoH tahmini (kapasite + iç direnç)
│   ├── bq76pl455.py        bq76PL455 komut protokolü (doğrudan mod)
│   ├── logger.py           CSV kaydı
│   ├── sim_mcu.py          batarya + MCU simülatörü
│   ├── transports/         simülatör, seri, CAN taşıma katmanları
│   └── ui/                 ana pencere, göstergeler, ayarlar penceresi
├── firmware/               TMS570 için C kodu (protokol + örnek entegrasyon)
├── docs/PROTOKOL.md        haberleşme protokolü
├── tools/                  MCU ve bq76PL455 emülatörleri, ekran görüntüsü aracı
├── packaging/              PyInstaller paketleme (build.py, bms_ui.spec, simge)
├── .github/workflows/      macOS + Windows otomatik derleme ve sürüm yükleme
├── tests/                  birim testleri (python -m pytest tests)
└── screenshots/            simülatörle alınmış ekran görüntüleri
```

## Ekran görüntüleri (simülatör)

| | |
|---|---|
| ![](screenshots/02_akim_paket.png) Darbeli yükte akım ve paket gerilimi | ![](screenshots/03_soh.png) Hücre başına SoH (H4 yaşlanmış) |
| ![](screenshots/04_ariza_olay_gunlugu.png) Arıza enjeksiyonu ve olay günlüğü | ![](screenshots/05_sicaklik_ariza.png) Aşırı ısınma ve kopuk sensör |
| ![](screenshots/06_bq_dogrudan.png) bq76PL455EVM doğrudan mod (emülatörle) | |

## Sonraki adımlar için öneriler

- Gerçek hücre veri sayfasına göre limitleri ve OCV tablosunu güncellemek
- Döngü cihazının kayıtlarını CSV'den içe aktarıp arayüzde tekrar oynatmak
- SoC/SoH için EKF (araştırma raporunda anlatılan yöntem); SoC hesabında SoH ile düzeltilmiş kapasiteyi kullanmak
- Firmware tarafında bq76PL455 sürücüsünü `bms_link` ile birleştirmek
