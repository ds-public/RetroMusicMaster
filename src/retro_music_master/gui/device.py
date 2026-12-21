"""再生機器への出力。"""

import sys
import time
from typing import Any

from retro_music_master.gui.engine import Engine

# 短すぎると、音の用意や描画で出力が途切れる（秒）
_LATENCY = 0.08
# 使わなくなってから機器を閉じるまでの時間（秒）
_IDLE = 20.0


class PlaybackError(Exception):
    """再生できない理由。"""


class Device:
    """Engine の音を再生機器へ送る。次の音にすぐ使えるよう、しばらくは開いたままにする。"""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._library: Any = None
        self._stream: Any = None
        self._last_active = 0.0
        # 出力が間に合わなかった回数
        self.underflows = 0

    def open(self) -> None:
        """使える状態にする。できない場合は PlaybackError にする。"""
        self._last_active = time.monotonic()
        if self._stream is not None and self._stream.active:
            return
        self.close()
        if self._library is None:
            try:
                import sounddevice
            except (ImportError, OSError) as error:
                message = f"再生用のライブラリ（sounddevice）を利用できません: {error}"
                raise PlaybackError(message) from error
            self._library = sounddevice
        try:
            self._start()
        except self._library.PortAudioError:
            # 起動した後に機器が変わった場合に備え、機器の一覧を作り直して一度だけ試す
            try:
                self._library._terminate()
                self._library._initialize()
                self._start()
            except self._library.PortAudioError as error:
                raise PlaybackError(f"再生機器を利用できません: {error}") from error

    def poll(self) -> bool:
        """使っていない機器を閉じる。再生中に機器が使えなくなっていれば False を返す。"""
        if self._engine.active:
            self._last_active = time.monotonic()
            return self._stream is not None and self._stream.active
        if self._stream is not None and time.monotonic() - self._last_active > _IDLE:
            self.close()
        return True

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.abort()
            except self._library.PortAudioError:
                # 機器が外された場合でも、閉じる処理は行う
                pass
            finally:
                stream.close()

    def _start(self) -> None:
        stream = self._library.OutputStream(
            samplerate=self._engine.sample_rate,
            channels=2,
            dtype="int16",
            device=self._device(),
            latency=_LATENCY,
            callback=self._fill,
        )
        try:
            stream.start()
        except self._library.PortAudioError:
            stream.close()
            raise
        self._stream = stream
        self._engine.latency = float(stream.latency)

    def _device(self) -> int | None:
        """使う機器の番号を返す。None は再生ライブラリの既定の機器を表す。

        Windows では、既定の機器の変更に追従する「サウンド マッパー」を使う。
        MME の一覧では常に先頭にある。
        """
        if sys.platform == "win32":
            for host in self._library.query_hostapis():
                if host["name"] == "MME" and host["default_output_device"] >= 0:
                    for index in host["devices"]:
                        if self._library.query_devices(index)["max_output_channels"]:
                            return index
        return None

    def _fill(self, output: Any, frames: int, _time: Any, status: Any) -> None:
        if status.output_underflow:
            self.underflows += 1
        output[:] = self._engine.fill(frames)
