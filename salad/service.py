import logging
import threading
from datetime import datetime, timedelta

from .booking import BookingRunner, CancellationRunner, status_result
from .schedule import KST, next_execution, next_week_dates, now_kst, schedule_due
from .store import Busy


class Service:
    def __init__(self, store, *, headless_login=False):
        self.store = store
        self.headless_login = headless_login
        self.stopping = threading.Event()

    def state(self):
        now = now_kst()
        config = self.store.settings()
        runs = self.store.runs()
        next_time = next_execution(now, config)
        return {"settings": config, "now": now.isoformat(),
                "next_execution": next_time.isoformat() if next_time else None,
                "dates": next_week_dates(now, config["weekdays"]),
                "booking_result": self.store.latest_booking_result(),
                "runs": runs, "busy": any(r["status"] == "running" for r in runs),
                "connection": self.store.meta("connection", {"connected": False, "authenticated": None}),
                "local_login_available": not self.headless_login,
                "credentials_saved": bool(self.store.meta("credentials")),
                "auth_preferences": self.store.meta("auth_preferences", {"auto_login": True}),
                "next_retry": self.retry_time(now),
                "automatic_login_blocked": bool(self.store.meta("auth_retry_blocked"))}

    def retry_time(self, now):
        now = now.astimezone(KST)
        settings = self.store.settings()
        if not schedule_due(now, settings):
            return None
        dates = next_week_dates(now, settings["weekdays"])
        if all((self.store.booking(day) or {}).get("status") in ("confirmed", "cancelled") for day in dates):
            return None
        monday = (now.date() - timedelta(days=now.weekday())).isoformat()
        blocked = self.store.meta("auth_retry_blocked", {}) or {}
        if blocked.get("week") == monday:
            return None
        runs = self.store.weekly_runs(monday)
        if not runs or runs[0]["status"] == "running":
            return None
        delays = (60, 300, 900, 1800, 3600)
        last = runs[0]
        due = datetime.fromisoformat(last["finished"] or last["started"]) + timedelta(
            seconds=delays[min(len(runs)-1, len(delays)-1)])
        cutoff = now.replace(hour=16, minute=0, second=0, microsecond=0) + timedelta(days=4-now.weekday())
        return due.isoformat() if due < cutoff else None

    def save_settings(self, value):
        if value.get("enabled") and not self.store.settings()["enabled"]:
            connection = self.store.meta("connection", {})
            checked = connection.get("checked_at")
            if not connection.get("connected") or not checked:
                raise Busy("먼저 로그인 연결과 예약 점검을 진행해 주세요.")
            from datetime import datetime
            if now_kst() - datetime.fromisoformat(checked) > timedelta(days=1):
                raise Busy("점검한 지 하루가 지났어요. 예약 점검을 다시 실행해 주세요.")
        return self.store.save_settings(value)

    def save_auth_preferences(self, value):
        if not isinstance(value, dict) or set(value) != {"auto_login"} or type(value["auto_login"]) is not bool:
            raise ValueError("자동 로그인 설정을 확인해 주세요.")
        self.store.set_meta("auth_preferences", value)
        return value

    def save_credentials(self, value):
        if value == {"clear": True}:
            self.store.clear_credentials()
            return False
        self.store.save_credentials(self.validate_credentials(value))
        return True

    @staticmethod
    def validate_credentials(value):
        if set(value) != {"username", "password"}:
            raise ValueError("아이디와 비밀번호를 입력해 주세요.")
        username, password = value["username"], value["password"]
        if (not isinstance(username, str) or not 0 < len(username.strip()) <= 256 or
                not isinstance(password, str) or not 0 < len(password) <= 256):
            raise ValueError("아이디와 비밀번호를 확인해 주세요.")
        return {"username": username.strip(), "password": password}

    def start_job(self, mode, schedule_key=None, dates=None, day=None, order_id=None, *,
                  login_credentials=None, remember_login=False):
        allowed = next_week_dates(now_kst(), [0,1,2,3,4])
        if dates is not None and (not isinstance(dates,list) or not dates or
                any(not isinstance(d,str) or d not in allowed for d in dates) or len(set(dates)) != len(dates)):
            raise ValueError("다음 주 월~금 중 신청할 날짜를 선택해 주세요.")
        if mode == "cancel" and (day not in allowed or not isinstance(order_id,str) or not order_id or not order_id.isalnum()):
            raise ValueError("취소할 날짜와 주문번호를 확인해 주세요.")
        if mode not in ("login", "auth-check", "check", "run", "status", "cancel"):
            raise ValueError("알 수 없는 작업이에요.")
        if mode == "run":
            now = now_kst()
            if now.weekday() > 4 or (now.weekday() == 4 and now.hour >= 16):
                raise ValueError("이번 주 신청 마감이 지났어요. 다음 주에 다시 실행해 주세요.")
        run_id = self.store.start_run(mode, schedule_key)
        threading.Thread(target=self._job, args=(run_id, mode, dates, day, order_id),
                         kwargs={"login_credentials": login_credentials, "remember_login": remember_login},
                         daemon=True).start()
        return run_id

    def _job(self, run_id, mode, selected_dates=None, day=None, order_id=None, *,
             login_credentials=None, remember_login=False):
        auth_verified = False
        try:
            from .browser import FreshMealBrowser, LoginRequired
            remember = self.store.meta("auth_preferences", {"auto_login": True})["auto_login"]
            credentials = self.store.credentials() if remember else None
            visible = mode == "login" and not self.headless_login
            with FreshMealBrowser(self.store.path.parent, visible=visible) as site:
                if login_credentials is not None:
                    owner = self.store.meta("login_owner")
                    if owner and owner != login_credentials["username"]:
                        raise LoginRequired("이 서비스에 연결한 CJ 계정으로 로그인해 주세요.")
                    site.login(auto_login=remember_login, credentials=login_credentials, fresh=True)
                    site.check_auth()
                    self.store.set_meta("login_owner", login_credentials["username"])
                    if remember_login:
                        self.store.save_credentials(login_credentials)
                    else:
                        self.store.clear_credentials()
                    self.store.set_meta("auth_preferences", {"auto_login": remember_login})
                elif mode == "login" and (credentials or not self.headless_login):
                    site.login(auto_login=remember, **({"credentials": credentials} if credentials else {}))
                    site.check_auth()
                else:
                    try:
                        site.check_auth()
                    except LoginRequired:
                        if not credentials:
                            raise
                        site.login(auto_login=True, credentials=credentials)
                        site.check_auth()
                auth_verified = True
                self.store.set_meta("auth_retry_blocked", None)
                connection = ({"connected": False} if login_credentials is not None
                              else self.store.meta("connection", {"connected": False}))
                connection.update(authenticated=True, auth_checked_at=now_kst().isoformat(), auth_error=None)
                self.store.set_meta("connection", connection)
                if mode == "auth-check":
                    result = None
                dates = selected_dates or next_week_dates(now_kst(), self.store.settings()["weekdays"])
                if mode == "auth-check":
                    pass
                elif mode == "status":
                    for target in next_week_dates(now_kst(),[0,1,2,3,4]):
                        local = self.store.booking(target)
                        if local and local["status"] == "cancel_pending":
                            confirmed = site.cancelled_order(local["order_id"])
                            if confirmed and confirmed["day"] == target:
                                self.store.set_booking(target,"cancelled",local["order_id"])
                    result = status_result(self.store,site.orders(),next_week_dates(now_kst(),[0,1,2,3,4]))
                elif mode == "cancel":
                    result = CancellationRunner(self.store,site).execute(day,order_id)
                else:
                    site.target_dates = dates
                    result = BookingRunner(self.store, site).execute(dates, "check" if mode == "login" else mode,
                                                                   rebook_cancelled=(mode=="run" and selected_dates is not None))
            if mode == "auth-check":
                self.store.finish_run(run_id, "ok", "프레시밀에 로그인되어 있어요. 예약은 변경하지 않았어요.")
                self.run_due_schedule(now_kst())
                return
            connection.update(connected=True, checked_at=now_kst().isoformat(), booking_error=None)
            self.store.set_meta("connection", connection)
            status = "attention" if result["attention"] else "ok"
            message = (result["days"][0]["message"] if mode == "cancel" else "확인이 필요한 날짜가 있어요.") if result["attention"] else (
                "예약을 취소했어요." if mode == "cancel" else
                "예약 상태를 새로고침했어요. 추가 신청은 하지 않았어요." if mode == "status" else
                "로그인과 예약 상태를 확인했어요. 추가 신청은 하지 않았어요." if mode != "run" else "예약 처리를 마쳤어요.")
            self.store.finish_run(run_id, status, message, result)
            if mode in ("login", "auth-check"):
                self.run_due_schedule(now_kst())
        except Exception as exc:
            from .browser import LoginRequired
            message = str(exc) if isinstance(exc, ValueError) else (
                "로그인은 확인했어요. 예약 화면을 읽지 못했으니 예약 점검을 다시 실행해 주세요." if auth_verified
                else "로그인 상태 확인에 실패했어요. 상태 확인을 다시 눌러 주세요.")
            connection = self.store.meta("connection", {"authenticated": None})
            connection["connected"] = False
            if isinstance(exc, LoginRequired) or (login_credentials is not None and not auth_verified):
                connection.update(authenticated=False, auth_checked_at=now_kst().isoformat(), auth_error=message)
            elif not auth_verified:
                connection["auth_error"] = message
            else:
                connection["booking_error"] = message
            self.store.set_meta("connection", connection)
            if mode == "run" and isinstance(exc, LoginRequired) and not auth_verified:
                with self.store.db() as db:
                    row = db.execute("SELECT schedule_key FROM runs WHERE id=?", (run_id,)).fetchone()
                if row and row["schedule_key"]:
                    week = row["schedule_key"].split(":", 1)[0]
                    self.store.set_meta("pending_auth_schedule", week)
                    self.store.set_meta("auth_retry_blocked", {"week": week, "at": now_kst().isoformat()})
            self.store.finish_run(run_id, "error", message)

    def scheduler(self):
        while not self.stopping.wait(15):
            try:
                now = now_kst()
                self.run_due_schedule(now)
            except Exception as exc:
                logging.exception("Schedule evaluation failed: %s", type(exc).__name__)

    def run_due_schedule(self, now):
        now = now.astimezone(KST)
        settings = self.store.settings()
        if not settings["enabled"]:
            return
        monday = (now.date() - timedelta(days=now.weekday())).isoformat()
        runs = self.store.weekly_runs(monday)
        active = any(run["status"] == "running" for run in self.store.runs())
        if schedule_due(now, settings) and not active:
            blocked = (self.store.meta("auth_retry_blocked", {}) or {}).get("week") == monday
            if not runs and not blocked:
                self.start_job("run", monday)
            else:
                retry = self.retry_time(now)
                if retry and now >= datetime.fromisoformat(retry):
                    self.start_job("run", f"{monday}:retry:{runs[0]['id']}")
        if now.weekday() != 4 or now.hour < 9:
            return
        if any(run["status"] == "running" for run in self.store.runs()):
            return
        check_key = f"{monday}:friday-check"
        if self.store.scheduled_run(check_key):
            return
        run = runs[0] if runs else None
        confirmed = {row["date"] for row in (run or {}).get("result", {}).get("days", [])
                     if row["status"] in ("booked", "existing", "cancelled")}
        if set(next_week_dates(now, settings["weekdays"])) - confirmed:
            self.start_job("status", check_key)
