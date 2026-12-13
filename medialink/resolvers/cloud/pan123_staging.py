"""123云盘「转存中转」：分享直链流量不足时，先转存到自有网盘 → 下载 → 删除。

接口来自 yun.123pan.cn 业务 JS（app.*.js 模块 80477/79757/89942），实测：
  基地址  https://api.123pan.cn/a/api/restful/goapi/v1
  POST /file/copy/async
        body = {"fileList":[{"fileId","size","etag","type","parentFileId",
                             "fileName","driveId":0}], "targetFileId":0,
                "shareKey":..., "sharePwd":...}
        -> {taskId}
  GET  /file/copy/task?taskId=...  -> status: 1/0=进行中, 2=成功, 3=失败, reason/errorCode
  POST /file/selfDownload/info (自有文件直链)
  POST /b/api/file/delete  {"fileId":...}  code 7301 成功

注意：
- payload 不是 fileIdList，是 fileList（含完整文件字段）+ targetFileId（0=根目录）
- 转存任务 errorCode 126「文件已被删除」= 分享实体失效或流量包耗尽
- 用自己文件复制验证过接口与 payload 正确（status=2）
"""
from __future__ import annotations

import time

import requests

from ...models import ResolveError

GOAPI = "https://api.123pan.cn/a/api/restful/goapi/v1"
BAPI = "https://api.123pan.cn/b/api"


class Pan123Staging:
    def __init__(self, session: requests.Session, token: str, url: str):
        self.s = session
        self.token = token
        self.url = url
        self.staged_id: str = ""

    @staticmethod
    def check(data: dict, url: str) -> None:
        code = data.get("code")
        if code in (0, 200, 7301):
            return
        raise ResolveError("unknown", f"123pan code={code}: {data.get('message', '')}", url)

    def transfer(self, files: list[dict], share_key: str = "", share_pwd: str = "", target: int = 0) -> bool:
        """转存文件到自有网盘。files 元素来自 share/get 的 InfoList。返回是否成功。"""
        file_list = [
            {
                "fileId": x["FileId"],
                "size": x.get("Size", 0),
                "etag": x.get("Etag", ""),
                "type": x.get("Type", 0),
                "parentFileId": x.get("ParentFileId", 0),
                "fileName": x.get("FileName", "file"),
                "driveId": 0,
            }
            for x in files
        ]
        body = {"fileList": file_list, "targetFileId": target}
        if share_key:
            body.update({"shareKey": share_key, "sharePwd": share_pwd})
        r = self.s.post(f"{GOAPI}/file/copy/async", json=body, timeout=20)
        data = r.json()
        self.check(data, self.url)
        task_id = (data.get("data") or {}).get("taskId")
        if not task_id:
            if (data.get("data") or {}).get("mode") == 2:
                return True
            return False
        for _ in range(30):
            time.sleep(1)
            t = self.s.get(f"{GOAPI}/file/copy/task", params={"taskId": task_id}, timeout=20).json()
            d = t.get("data") or {}
            status = d.get("status")
            if status == 2:
                return True
            if status == 3:
                raise ResolveError(
                    "expired",
                    f"转存失败: {d.get('reason', '未知')} (errorCode={d.get('errorCode')})",
                    self.url,
                )
        raise ResolveError("unknown", "转存任务超时", self.url)

    def list_own(self, parent: int = 0) -> list[dict]:
        r = self.s.get(
            f"{BAPI}/file/list/new",
            params={
                "parentFileId": parent, "driveId": 0, "limit": 100,
                "orderDirection": "desc", "orderBy": "file_id",
                "trashed": False, "next": 1,
            },
            timeout=20,
        )
        data = r.json()
        self.check(data, self.url)
        return (data.get("data") or {}).get("InfoList") or []

    def direct(self, file: dict) -> str:
        """自有文件直链。接口来自 123pan-cli: /a/api/file/download_info。"""
        body = {
            "driveId": 0,
            "etag": file.get("Etag", ""),
            "fileId": file["FileId"],
            "s3keyFlag": file.get("S3KeyFlag", ""),
            "type": file.get("Type", 0),
            "fileName": file.get("FileName", "file"),
            "size": file.get("Size", 0),
        }
        r = self.s.post("https://api.123pan.cn/a/api/file/download_info", json=body, timeout=20)
        data = r.json()
        self.check(data, self.url)
        return (data.get("data") or {}).get("DownloadUrl", "") or (data.get("data") or {}).get("RedirectUrl", "")

    def cleanup(self, file_id: int | str | None = None) -> bool:
        fid = file_id or self.staged_id
        if not fid:
            return False
        r = self.s.post(f"{BAPI}/file/delete", json={"fileId": fid}, timeout=20)
        try:
            self.check(r.json(), self.url)
            return True
        except ResolveError:
            return False
