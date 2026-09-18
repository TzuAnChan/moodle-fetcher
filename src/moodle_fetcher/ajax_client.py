import json

from .auth import MoodleSession


class MoodleAjaxError(Exception):
    def __init__(self, methodname: str, payload: dict):
        self.methodname = methodname
        self.payload = payload
        message = payload.get("message") or payload.get("errorcode") or str(payload)
        super().__init__(f"{methodname} 失敗: {message}")


def call(session: MoodleSession, methodname: str, args: dict | None = None) -> object:
    """呼叫 Moodle 內部 AJAX 服務（/lib/ajax/service.php），跟 Moodle 自己的
    Dashboard / 日曆 / 訊息 JS 用的是同一套，靠 session cookie + sesskey 驗證，
    不需要官方 Web Service token。
    """
    url = f"{session.config.moodle_url_stripped}/lib/ajax/service.php?sesskey={session.sesskey}&info={methodname}"
    body = [{"index": 0, "methodname": methodname, "args": args or {}}]

    response = session.context.request.post(
        url,
        data=json.dumps(body),
        headers={"Content-Type": "application/json"},
    )
    if not response.ok:
        raise MoodleAjaxError(methodname, {"message": f"HTTP {response.status}"})

    results = response.json()
    result = results[0]
    if result.get("error"):
        raise MoodleAjaxError(methodname, result)
    return result["data"]
