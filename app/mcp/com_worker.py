"""Aspen COM 专用 STA 单线程执行器与跨进程命名互斥锁。

边界条件
--------
* 所有 COM 调用只在同一个守护线程内执行,队列与返回值只承载纯 Python 数据;
  `McpWorkerAspenGateway` 用 `_WorkerSession` 句柄代替真实 COM session 跨线程传递。
* `pythoncom` / `win32event` 均在函数内惰性导入:无 pywin32 环境下模块可正常导入,
  假网关测试回退到进程内 `threading.Lock` 互斥。
* Windows 互斥锁的所有权属于线程,因此取锁、执行、释放全部在 worker 线程内完成。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import queue
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from app.services.errors import ErrorCode, ServiceError

MUTEX_NAME = r"Local\Casebook.AspenLiveRead"
DEFAULT_MUTEX_TIMEOUT_MS = 600_000
_WAIT_OBJECT_0 = 0
_WAIT_ABANDONED = 0x80
_STOP = object()


@contextmanager
def _locked(lock: threading.Lock, timeout_ms: int) -> Iterator[None]:
    acquired = lock.acquire(timeout=max(0.0, timeout_ms / 1000.0))
    if not acquired:
        raise ServiceError(
            "另一个 Casebook 实例正在读取 Aspen",
            ErrorCode.ASPEN_UNAVAILABLE,
            status=503,
        )
    try:
        yield
    finally:
        lock.release()


class WindowsNamedMutex:
    """Windows `Local\\` 命名互斥锁;只能在持有它的线程内释放。"""

    def __init__(self, name: str = MUTEX_NAME, timeout_ms: int = DEFAULT_MUTEX_TIMEOUT_MS) -> None:
        self.name = name
        self.timeout_ms = int(timeout_ms)

    def __enter__(self) -> WindowsNamedMutex:
        import win32api
        import win32event

        self._win32api = win32api
        self._win32event = win32event
        handle = win32event.CreateMutex(None, False, self.name)
        self._handle = handle
        rc = win32event.WaitForSingleObject(handle, self.timeout_ms)
        if rc not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            win32api.CloseHandle(handle)
            self._handle = None
            raise ServiceError(
                "另一个 Casebook 实例正在读取 Aspen",
                ErrorCode.ASPEN_UNAVAILABLE,
                status=503,
            )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        handle = getattr(self, "_handle", None)
        if handle is None:
            return
        self._handle = None
        try:
            self._win32event.ReleaseMutex(handle)
        finally:
            self._win32api.CloseHandle(handle)


class AspenComWorker:
    """专用 STA 线程队列执行器;同一实例的所有任务串行执行。"""

    def __init__(self, mutex_name: str = MUTEX_NAME) -> None:
        self.mutex_name = mutex_name
        self._queue: queue.Queue[Any] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._start_lock = threading.Lock()
        self._init_error: BaseException | None = None
        self._fallback_mutex = threading.Lock()
        self.thread_ident: int | None = None
        self.co_init_thread_ident: int | None = None

    def _ensure_started(self) -> None:
        with self._start_lock:
            if self._thread is not None:
                return
            self._ready = threading.Event()
            self._init_error = None
            self._thread = threading.Thread(
                target=self._thread_main, name="casebook-mcp-sta-worker", daemon=True
            )
            self._thread.start()
            self._ready.wait(timeout=15.0)
            if self._init_error is not None:
                self._thread = None
                raise RuntimeError("COM worker 线程初始化失败") from self._init_error

    def _thread_main(self) -> None:
        pc_mod = None
        try:
            try:
                import pythoncom as _pythoncom
            except ImportError:
                _pythoncom = None
            pc_mod = _pythoncom
            if pc_mod is not None:
                pc_mod.CoInitializeEx(pc_mod.COINIT_APARTMENTTHREADED)
                self.co_init_thread_ident = threading.get_ident()
        except BaseException as exc:
            self._init_error = exc
            self._ready.set()
            return

        self.thread_ident = threading.get_ident()
        self._ready.set()
        try:
            while True:
                item = self._queue.get()
                if item is _STOP:
                    break
                fn, args, kwargs, fut = item
                if not fut.set_running_or_notify_cancel():
                    continue
                try:
                    result = fn(*args, **kwargs)
                except Exception as exc:
                    fut.set_exception(exc)
                else:
                    fut.set_result(result)
        finally:
            if pc_mod is not None:
                try:
                    pc_mod.CoUninitialize()
                except Exception:
                    pass

    def on_worker_thread(self) -> bool:
        return self.thread_ident is not None and threading.get_ident() == self.thread_ident

    def submit(
        self, fn: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> concurrent.futures.Future:
        self._ensure_started()
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self._queue.put((fn, args, kwargs, fut))
        return fut

    async def call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """在专用 worker 线程执行并异步等待结果。"""
        return await asyncio.wrap_future(self.submit(fn, *args, **kwargs))

    def call_sync(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """同步入口(供 `LiveAspenGateway` 同步协议调用);已在 worker 线程时直接内联执行。"""
        if self.on_worker_thread():
            return fn(*args, **kwargs)
        return self.submit(fn, *args, **kwargs).result()

    def _run_exclusive_sync(
        self,
        fn: Callable[..., Any],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        timeout_ms: int,
    ) -> Any:
        mutex_cm = self._default_mutex(timeout_ms)
        with mutex_cm:
            return fn(*args, **kwargs)

    def _default_mutex(self, timeout_ms: int):
        try:
            import win32event  # noqa: F401
        except ImportError:
            return _locked(self._fallback_mutex, timeout_ms)
        return WindowsNamedMutex(self.mutex_name, timeout_ms)

    async def call_exclusive(
        self,
        fn: Callable[..., Any],
        *args: Any,
        timeout_ms: int = DEFAULT_MUTEX_TIMEOUT_MS,
        **kwargs: Any,
    ) -> Any:
        """在 worker 线程内持进程间互斥锁执行整个操作(取锁/执行/释放同线程)。"""
        return await self.call(self._run_exclusive_sync, fn, args, kwargs, timeout_ms)

    def close(self) -> None:
        """停止 worker 线程并在线程收尾时执行 `CoUninitialize`;幂等。"""
        with self._start_lock:
            thread = self._thread
            if thread is None:
                return
            self._thread = None
        if self.on_worker_thread():
            self._queue.put(_STOP)
            return
        self._queue.put(_STOP)
        if thread.is_alive():
            thread.join(timeout=15.0)

    def __enter__(self) -> AspenComWorker:
        self._ensure_started()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


@dataclass(frozen=True)
class _WorkerSession:
    """跨线程传递的纯 Python 会话句柄;真实 COM session 留在 worker 线程字典里。"""

    token: int
    model_path: str


class McpWorkerAspenGateway:
    """`LiveAspenGateway` 包装器:把 attach / read_case 都委托给 COM worker 线程。"""

    def __init__(self, base_gateway: Any, worker: AspenComWorker) -> None:
        self.base = base_gateway
        self.worker = worker
        self._sessions: dict[int, Any] = {}
        self._next_token = 0
        self._session_lock = threading.Lock()

    def _attach_local(self, model_path: str | None) -> _WorkerSession:
        session = self.base.attach(model_path)
        session_path = str(getattr(session, "model_path", "") or model_path or "")
        with self._session_lock:
            self._next_token += 1
            token = self._next_token
            self._sessions[token] = session
        return _WorkerSession(token=token, model_path=session_path)

    def attach(self, model_path: str | None = None) -> _WorkerSession:
        if self.worker.on_worker_thread():
            return self._attach_local(model_path)
        return self.worker.call_sync(self._attach_local, model_path)

    def _read_local(
        self,
        session: Any,
        include_composition: bool,
        include_profiles: bool,
        progress: Any,
        on_phase: Any,
    ) -> dict:
        real_session = session
        if isinstance(session, _WorkerSession):
            with self._session_lock:
                real_session = self._sessions.get(session.token)
            if real_session is None:
                raise ServiceError(
                    "Aspen 会话句柄已失效,请重新附着", ErrorCode.CONFLICT, status=409
                )
        return self.base.read_case(
            real_session,
            include_composition=include_composition,
            include_profiles=include_profiles,
            progress=progress,
            on_phase=on_phase,
        )

    def read_case(
        self,
        session: Any,
        include_composition: bool = False,
        include_profiles: bool = True,
        progress: Any = None,
        on_phase: Any = None,
    ) -> dict:
        args = (session, include_composition, include_profiles, progress, on_phase)
        if self.worker.on_worker_thread():
            return self._read_local(*args)
        return self.worker.call_sync(self._read_local, *args)
