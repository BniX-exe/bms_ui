"""bq76PL455EVM'e PC'den doğrudan bağlantı (FTDI USB-TTL kablo, EVM J3).

TMS570 firmware'i hazır olmadan gerçek hücreleri izlemek için. Bu modda PC,
MCU'nun yapacağı işi yapar: bq76PL455'i yapılandırır, periyodik olarak
örnekletir, dengeleme kaydını (CBENBL) yazar.

Kablo bağlantısı (TTL-232R-5V -> EVM J3, TI EVM kılavuzu SLUUBA7):
    GND -> J3-1, CTS# <- J3-2 (nFAULT), TXD -> J3-4 (RX), RXD <- J3-5 (TX),
    RTS# -> J3-6 (WAKE).  SW2 = SINGLE.  Varsayılan hız 250 kbaud.
Akım ölçülmez (akım kartı TMS570'e bağlanacak).

UYARI: Yazılım donanım üzerinde henüz denenmedi; ilk denemede olay
günlüğündeki ham yanıtlara bakın.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import List, Optional

from .. import bq76pl455 as BQ
from .. import protocol as P
from ..model import Snapshot
from .base import Event, Transport, TransportError

STATUS_NO_CURRENT = 1 << 9   # model.STATUS_BITS[9]


class BqDirectTransport(Transport):
    name = "bq76PL455EVM doğrudan"

    def __init__(self, port: str, baud: int = 250000, n_cells: int = 8, n_aux: int = 4,
                 dev: int = 0, period_ms: int = 250, init_device: bool = True,
                 ntc=(5.0, 10000.0, 10000.0, 3435.0),
                 comp_uv_v: float = 2.80, comp_ov_v: float = 4.25) -> None:
        self.port = port
        self.baud = baud
        self.n_cells = n_cells
        self.n_aux = n_aux
        self.dev = dev
        self.period_ms = period_ms
        self.init_device = init_device
        self.ntc = ntc
        # Donanım karşılaştırıcı eşikleri (ikincil koruma); Ayarlar'daki arıza limitleri
        self.comp_uv_code = BQ.comp_uv_code(comp_uv_v)
        self.comp_ov_code = BQ.comp_ov_code(comp_ov_v)
        self.ser = None
        self.q: "queue.Queue[Event]" = queue.Queue()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.auto_balance = False
        self.balance_thr_mv = 10
        self.manual_mask = 0
        self.ok = 0
        self.errors = 0
        self._last_fault_sum = None
        self._pending_clear = False
        self._last_open_aux: list = []
        self._last_aux: list = []
        self.raw_log_left = 30   # ilk 30 işlem ham olarak günlüğe

    # ------------------------------------------------------------------
    def open(self) -> None:
        try:
            import serial
        except ImportError as e:
            raise TransportError("pyserial kurulu değil") from e
        if not self.port:
            raise TransportError("Seri port seçilmedi")
        try:
            self.ser = serial.serial_for_url(self.port, baudrate=self.baud, timeout=0.05,
                                             write_timeout=0.2)
        except Exception as e:
            raise TransportError(f"{self.port} açılamadı: {e}") from e
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bq76pl455", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        if self.ser:
            try:
                self._write(BQ.write_reg(self.dev, BQ.REG_CBENBL, 0, 2))   # dengelemeyi kapat
            except Exception:
                pass
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None

    def poll(self) -> List[Event]:
        out: List[Event] = []
        while True:
            try:
                ev = self.q.get_nowait()
            except queue.Empty:
                break
            if ev[0] == "error":
                raise TransportError(str(ev[1]))
            out.append(ev)
        return out

    def send_command(self, cmd: int, *args) -> None:
        res = 0
        with self._lock:
            if cmd == P.CMD_SET_BALANCE_MASK:
                self.auto_balance = False
                self.manual_mask = args[0] & ((1 << self.n_cells) - 1)
            elif cmd == P.CMD_SET_AUTO_BALANCE:
                self.auto_balance = bool(args[0])
                self.balance_thr_mv = int(args[1])
                if not self.auto_balance:
                    self.manual_mask = 0
            elif cmd == P.CMD_SET_PERIOD:
                self.period_ms = max(100, int(args[0]))
            elif cmd == P.CMD_CLEAR_FAULTS:
                self._pending_clear = True
            elif cmd != P.CMD_PING:
                res = 1
        self.q.put(("ack", (cmd, res)))

    def stats(self) -> str:
        return f"{self.port} @ {self.baud}  bq yanıt: {self.ok}  hata: {self.errors}"

    # ------------------------------------------------------------------
    def _write(self, frame: bytes) -> None:
        self.ser.write(frame)

    def _transact(self, frame: bytes, expect_len: Optional[int] = None, timeout: float = 0.3) -> bytes:
        """Yanıtlı komut gönder, yanıt verisini döndür. İlk işlemler ve tüm hatalar
        ham TX/RX olarak olay günlüğüne yazılır."""
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass
        self._write(frame)
        buf = bytearray()
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            chunk = self.ser.read(256)
            if chunk:
                buf += chunk
                r = BQ.find_response(bytes(buf), expect_len)
                if r is not None:
                    data, _end, skipped = r
                    if self.raw_log_left > 0:
                        self.raw_log_left -= 1
                        self._text(f"TX {frame.hex(' ').upper()}  |  RX {bytes(buf).hex(' ').upper()}"
                                   + (f"  ({skipped} bayt atlandı)" if skipped else ""))
                    return data
        raise TimeoutError(f"bq76PL455 yanıt vermedi. TX {frame.hex(' ').upper()}  |  "
                           f"RX {bytes(buf).hex(' ').upper() or '(hiç bayt gelmedi)'}")

    def _write_logged(self, frame: bytes) -> None:
        if self.raw_log_left > 0:
            self.raw_log_left -= 1
            self._text(f"TX {frame.hex(' ').upper()}  (yanıtsız)")
        self._write(frame)

    def _text(self, s: str) -> None:
        self.q.put(("text", s))

    def _wake_pulse(self, attempt: int) -> None:
        """WAKE darbesi + haberleşme reset (UART break). Her denemede bekleme uzar:
        uyuyan (shutdown) cihazın kalkması birkaç ms sürer, ilk bağlantıda
        tek kısa darbe yetmeyebiliyor."""
        ser = self.ser
        hold = 0.01 * attempt            # 10, 20, 30 ms
        settle = 0.05 * attempt          # 50, 100, 150 ms
        try:
            ser.rts = True               # RTS# düşük -> WAKE yüksek (TI örneği gibi darbe)
            time.sleep(hold)
            ser.rts = False
        except Exception:
            pass
        time.sleep(settle)
        try:
            ser.send_break(0.001)        # hızı 250k varsayılana döndürür
        except Exception:
            pass
        time.sleep(0.02)
        try:
            ser.reset_input_buffer()
        except Exception:
            pass

    def _wake_and_init(self, attempts: int = 3) -> None:
        last_err: Optional[Exception] = None
        for attempt in range(1, attempts + 1):
            self._wake_pulse(attempt)
            try:
                self._init_once()
                if attempt > 1:
                    self._text(f"bq76PL455 {attempt}. uyandırma denemesinde yanıt verdi")
                return
            except TimeoutError as e:
                last_err = e
                if attempt < attempts:
                    self._text(f"Yanıt yok ({attempt}/{attempts}), cihaz tekrar uyandırılıyor...")
        raise TimeoutError(f"{attempts} denemede yanıt alınamadı. Kontrol: EVM beslemesi, "
                           f"SW2=SINGLE, kablo J3, bağlantı modu. Son hata: {last_err}")

    def _soft_reset(self) -> None:
        """Cihazı reset durumuna döndür: önceki oturumdan kalan yapılandırma ve
        (unlatched modda takılı kalmış) arızalar silinir, RAM kayıtları EEPROM'dan
        yeniden yüklenir. Güç kesilmez, dengeleme kapanır."""
        self._write_logged(BQ.write_reg(0, BQ.REG_DEV_CNTRL, BQ.DEV_CNTRL_SOFT_RESET, 1, broadcast=True))
        time.sleep(0.05)                 # yeniden başlatma (UART için 200 µs yeterli, pay bırakıldı)
        try:
            self.ser.send_break(0.001)   # UART senkronunu sıfırla
        except Exception:
            pass
        time.sleep(0.02)
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass

    def _init_once(self) -> None:
        d = self.dev
        if self.init_device:
            self._soft_reset()
            for fr in (
                # Kilitli arıza + karşılaştırıcılar açık + otomatik adresleme (bkz. BQ.DEVCONFIG_VALUE)
                BQ.write_reg(0, BQ.REG_DEVCONFIG, BQ.DEVCONFIG_VALUE, 1, broadcast=True),
                BQ.write_reg(0, BQ.REG_DEV_CNTRL, BQ.DEV_CNTRL_AUTO_ADDRESS, 1, broadcast=True),
                BQ.write_reg(0, BQ.REG_ADDR, d, 1, broadcast=True),          # ilk (tek) cihaza adres ver
            ):
                self._write_logged(fr)
                time.sleep(0.005)
        # Adres okuma artık zorunlu: yanıt yoksa yeniden uyandırılır
        addr = self._transact(BQ.read_reg(d, BQ.REG_ADDR, 1), expect_len=1, timeout=0.4)
        self._text(f"bq76PL455 bulundu, adres {addr[0]}")
        if self.init_device:
            for fr in (
                # Kayıt yazmaları checksum'ı değiştirir: CHIP arızası çıkmasın diye önce maskele
                BQ.write_reg(d, BQ.REG_MASK_DEV, 0x8000, 2),
                # NCHAN: kullanılmayan kanalların (9-16) UV/OV arızalarını ve karşılaştırıcılarını kapatır
                BQ.write_reg(d, BQ.REG_NCHAN, self.n_cells, 1),
                BQ.write_reg(d, BQ.REG_SMPL_DLY1, 0x00, 1),
                BQ.write_reg(d, BQ.REG_CELL_SPER, 0xBC, 1),   # 60 µs hücre / 100 µs sıcaklık (SLVA617)
                BQ.write_reg(d, BQ.REG_OVERSMPL, 0x00, 1),
                BQ.write_reg(d, BQ.REG_CHANNELS, BQ.channels_value(self.n_cells, self.n_aux), 4),
                BQ.write_reg(d, BQ.REG_CBENBL, 0x0000, 2),
                BQ.write_reg(d, BQ.REG_COMP_UV, self.comp_uv_code, 1),
                BQ.write_reg(d, BQ.REG_COMP_OV, self.comp_ov_code, 1),
            ):
                self._write_logged(fr)
                time.sleep(0.005)
            self._clear_faults()
            self._verify_config()
        self._text(f"Yapılandırıldı: {self.n_cells} hücre, {self.n_aux} AUX, "
                   f"kanal maskesi 0x{BQ.channels_value(self.n_cells, self.n_aux):08X}")

    def _read(self, reg: int, nbytes: int) -> int:
        return int.from_bytes(self._transact(BQ.read_reg(self.dev, reg, nbytes), expect_len=nbytes), "big")

    def _verify_config(self) -> None:
        """Yazılan kritik kayıtları geri oku; farklıysa günlüğe yaz."""
        try:
            dc, nch = self._read(BQ.REG_DEVCONFIG, 1), self._read(BQ.REG_NCHAN, 1)
            cuv, cov = self._read(BQ.REG_COMP_UV, 1), self._read(BQ.REG_COMP_OV, 1)
        except (TimeoutError, ValueError) as e:
            self._text(f"Yapılandırma geri okunamadı: {e}")
            return
        ok = dc == BQ.DEVCONFIG_VALUE and nch == self.n_cells
        self._text(f"{'Doğrulandı' if ok else 'UYARI: beklenenden farklı'}: DEVCONFIG=0x{dc:02X} "
                   f"NCHAN={nch}  karşılaştırıcı UV {BQ.comp_uv_volts(cuv):.3f} V / "
                   f"OV {BQ.comp_ov_volts(cov):.3f} V")

    def _sync_checksum(self) -> None:
        """CSUM <- CSUM_RSLT (yalnızca RAM kaydı, EEPROM'a yazılmaz). Yapılandırma
        yazmalarından sonra USER_CKSUM_ERR (CHIP) bu eşleşmeyle kendiliğinden kalkar;
        maske yalnızca yenisini engeller, var olanı silmez (veri sayfası 7.3.12.6)."""
        try:
            rslt = self._read(BQ.REG_CSUM_RSLT, 4)
        except (TimeoutError, ValueError) as e:
            self._text(f"CSUM_RSLT okunamadı: {e}")
            return
        self._write(BQ.write_reg(self.dev, BQ.REG_CSUM, rslt, 4))
        time.sleep(0.005)

    def _clear_faults(self) -> None:
        d = self.dev
        self._sync_checksum()
        self._write(BQ.write_reg(d, BQ.REG_FAULT_SUM, 0xFFC0, 2))   # tüm arıza türlerini (ayrıntılarıyla) sıfırla
        time.sleep(0.005)
        self._write(BQ.write_reg(d, BQ.REG_STATUS, 0x38, 1))        # STACK_FAULT_DET, COMM_CLEAR, COMM_RESET
        time.sleep(0.005)

    def _report_faults(self, fs: int) -> None:
        """FAULT_SUM değiştiğinde: bitleri açıkla, ayrıntı kayıtlarını oku."""
        if not fs:
            self._text("FAULT_SUM = 0x0000 (arıza yok)")
            return
        self._text(f"FAULT_SUM = 0x{fs:04X}: " + "; ".join(BQ.decode_fault_sum(fs)))
        done = set()
        for bit, (reg, nb, is_cells) in BQ.FAULT_DETAIL_REGS.items():
            if not fs & (1 << bit) or reg in done:
                continue
            done.add(reg)
            try:
                v = int.from_bytes(self._transact(BQ.read_reg(self.dev, reg, nb), expect_len=nb), "big")
            except (TimeoutError, ValueError) as e:
                self._text(f"  0x{reg:02X} okunamadı: {e}")
                continue
            short = BQ.FAULT_SUM_BITS[bit][0]
            if is_cells:
                self._text(f"  {short} ayrıntı (0x{reg:02X}) = 0x{v:04X}  kanallar: {BQ.cells_from_mask(v)}")
            elif reg in (BQ.REG_FAULT_SYS, BQ.REG_FAULT_DEV):
                names = BQ.FAULT_SYS_BITS if reg == BQ.REG_FAULT_SYS else BQ.FAULT_DEV_BITS
                self._text(f"  {short} ayrıntı (0x{reg:02X}) = 0x{v:0{nb * 2}X}  {BQ.decode_bits(v, names)}")
                if reg == BQ.REG_FAULT_SYS:
                    aux = [self._last_aux[i] for i in self._last_open_aux if i < len(self._last_aux)]
                    for h in BQ.fault_sys_hints(v, sum(aux) / len(aux) if aux else None):
                        self._text(f"  → {h}")
            else:
                self._text(f"  {short} ayrıntı (0x{reg:02X}) = 0x{v:0{nb * 2}X}")

    def _run(self) -> None:
        t0 = time.monotonic()
        try:
            self._wake_and_init()
        except Exception as e:
            self.q.put(("error", f"bq76PL455 başlatılamadı: {e}"))
            return
        seq = 0
        consecutive_err = 0
        applied_mask = 0
        next_t = time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            if now < next_t:
                time.sleep(min(0.01, next_t - now))
                continue
            next_t = now + self.period_ms / 1000.0
            try:
                data = self._transact(BQ.sample_command(self.dev), expect_len=2 * (self.n_cells + self.n_aux))
                cells, aux = BQ.decode_samples(data, self.n_cells, self.n_aux)
                temps = [BQ.ntc_temperature(v, *self.ntc) for v in aux]
                self._last_aux = aux
                status = STATUS_NO_CURRENT
                open_aux = [i for i, t in enumerate(temps) if t != t]
                if open_aux:
                    status |= 1 << 4    # sıcaklık sensörü açık/kısa devre
                if open_aux != self._last_open_aux:
                    self._last_open_aux = open_aux
                    if open_aux:
                        self._text("Sıcaklık girişi okunamıyor (NTC takılı değil / kablo açık ya da kısa): "
                                   + ", ".join(f"AUX{i} = {aux[i]:.2f} V" for i in open_aux))
                    else:
                        self._text("Tüm sıcaklık girişleri okunuyor")
                # nFAULT -> CTS# (aktif düşük)
                if "://" not in self.port:   # gerçek FTDI kablo (emülatörde CTS yok)
                    try:
                        if self.ser.cts:
                            status |= 1 << 1
                    except Exception:
                        pass
                if self._pending_clear:
                    self._pending_clear = False
                    self._write(BQ.write_reg(self.dev, BQ.REG_MASK_DEV, 0x8000, 2))
                    time.sleep(0.005)
                    self._clear_faults()
                    self._text("Arıza temizleme gönderildi (CSUM <- CSUM_RSLT, FAULT_SUM <- 0xFFC0, "
                               "STATUS <- 0x38)")
                    self._last_fault_sum = None   # sonucu yeniden raporla
                fs = int.from_bytes(self._transact(BQ.read_reg(self.dev, BQ.REG_FAULT_SUM, 2), expect_len=2), "big")
                if fs:
                    status |= 1 << 1
                if fs != self._last_fault_sum:
                    self._last_fault_sum = fs
                    self._report_faults(fs)
                # Dengeleme (PC burada MCU'nun yerine karar veriyor)
                with self._lock:
                    if self.auto_balance:
                        vmin = min(cells)
                        want = sum(1 << i for i, v in enumerate(cells)
                                   if (v - vmin) * 1000 > self.balance_thr_mv)
                        status |= 1 << 8
                    else:
                        want = self.manual_mask
                actual = int.from_bytes(self._transact(BQ.read_reg(self.dev, BQ.REG_CBENBL, 2), expect_len=2), "big")
                if actual != want:
                    self._write(BQ.write_reg(self.dev, BQ.REG_CBENBL, want, 2))
                    if want != applied_mask:
                        self._text(f"CBENBL <- 0x{want:04X}")
                    applied_mask = want
                    # yazılanı geri oku: ekranda cihazın gerçek durumu görünsün
                    actual = int.from_bytes(self._transact(BQ.read_reg(self.dev, BQ.REG_CBENBL, 2), expect_len=2), "big")
                seq = (seq + 1) & 0xFF
                snap = Snapshot(mcu_time_ms=int((time.monotonic() - t0) * 1000), cell_v=cells,
                                temps_c=temps, pack_v=sum(cells), current_a=0.0,
                                balance_mask=actual, status=status, mcu_soc=None, seq=seq)
                self.ok += 1
                consecutive_err = 0
                self.q.put(("snapshot", snap))
            except (TimeoutError, ValueError) as e:
                self.errors += 1
                consecutive_err += 1
                if consecutive_err in (1, 5) or consecutive_err % 20 == 0:
                    self._text(f"Hata: {e}")
            except Exception as e:  # port koptu vb.
                self.q.put(("error", f"Seri port hatası: {e}"))
                return
