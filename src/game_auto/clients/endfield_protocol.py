"""Endfield Protocol Terminal API 客户端。

封装 https://end-api.shallow.ink 的终末地数据查询与签到接口。
api_key 从 https://end.shallow.ink/ 获取。
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

LOGGER = logging.getLogger("GameAutomation")

ENDFIELD_PROTOCOL_CONFIG_KEY = "endfield_protocol"

API_BASE = "https://end-api.shallow.ink"


def _request(
    method: str,
    path: str,
    params: Optional[Dict[str, Any]] = None,
    body: Optional[Dict[str, Any]] = None,
    api_key: Optional[str] = None,
    framework_token: Optional[str] = None,
    timeout: int = 15,
) -> Optional[Dict[str, Any]]:
    url = API_BASE + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        url += "?" + urlencode(clean)

    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    if framework_token:
        headers["X-Framework-Token"] = framework_token

    data = json.dumps(body).encode("utf-8") if body else None
    req = Request(url, data=data, method=method, headers=headers)

    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            result = json.loads(raw)
    except HTTPError as exc:
        LOGGER.error("[EndfieldProtocol] HTTP %s %s → %s", method, url, exc.code, exc_info=True)
        return None
    except URLError as exc:
        LOGGER.error("[EndfieldProtocol] 网络错误 %s %s: %s", method, url, exc.reason, exc_info=True)
        return None
    except Exception as exc:
        LOGGER.error("[EndfieldProtocol] 请求异常 %s %s: %s", method, url, exc, exc_info=True)
        return None

    if isinstance(result, dict) and result.get("code") != 0:
        LOGGER.error("[EndfieldProtocol] API 失败 %s %s: code=%s msg=%s",
                      method, url, result.get("code"), result.get("message", ""))
        return None

    return result


class EndfieldProtocolClient:
    """Endfield Protocol Terminal 客户端。"""

    def __init__(self, api_key: Optional[str] = None, framework_token: Optional[str] = None):
        self.api_key = api_key
        self.framework_token = framework_token

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        return _request("GET", path, params=params,
                        api_key=self.api_key, framework_token=self.framework_token)

    def _post(self, path: str, params: Optional[Dict[str, Any]] = None,
              body: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        return _request("POST", path, params=params, body=body,
                        api_key=self.api_key, framework_token=self.framework_token)

    def attendance(self, role_id: str, server_id: str) -> Optional[Dict[str, Any]]:
        return self._post("/api/endfield/attendance",
                          params={"role_id": role_id, "server_id": server_id})

    def note(self, role_id: str, server_id: str) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/note",
                         params={"roleId": role_id, "serverId": server_id})

    def stamina(self, role_id: str, server_id: str) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/stamina",
                         params={"roleId": role_id, "serverId": server_id})

    def card_detail(self, role_id: str, server_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/card/detail",
                         params={"roleId": role_id, "serverId": server_id, "userId": user_id})

    def card_char(
        self,
        role_id: str,
        server_id: str,
        inst_id: Optional[str] = None,
        operator_id: Optional[str] = None,
        char_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if inst_id:
            params = {"instId": inst_id, "roleId": role_id, "serverId": server_id}
        else:
            params = {"operatorId": operator_id, "charId": char_id,
                      "roleId": role_id, "serverId": server_id}
        return self._get("/api/endfield/card/char", params=params)

    def spaceship(self, role_id: str, server_id: str) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/spaceship",
                         params={"roleId": role_id, "serverId": server_id})

    def domain(self, role_id: str, server_id: str) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/domain",
                         params={"roleId": role_id, "serverId": server_id})

    def achieve(self, role_id: str, server_id: str) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/achieve",
                         params={"roleId": role_id, "serverId": server_id})

    def search_chars(self) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/search/chars")

    def gacha_accounts(self) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/gacha/accounts")

    def gacha_fetch(self, role_id: str) -> Optional[Dict[str, Any]]:
        return self._post("/api/endfield/gacha/fetch", body={"role_id": role_id})

    def gacha_records(
        self, pools: str, page: int = 1, limit: int = 500
    ) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/gacha/records",
                         params={"pools": pools, "page": str(page), "limit": str(limit)})

    def gacha_stats(self) -> Optional[Dict[str, Any]]:
        return self._get("/api/endfield/gacha/stats")

    def gacha_global_stats(
        self, pool_period: Optional[str] = None, provider: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        params: Dict[str, Any] = {}
        if pool_period:
            params["pool_period"] = pool_period
        if provider:
            params["provider"] = provider
        return self._get("/api/endfield/gacha/global-stats", params=params or None)

    def all_gacha_records(self, pools: str) -> Optional[List[Dict[str, Any]]]:
        """分页拉全部记录；页数硬上限 + 首条恒定熔断（审计 P2-5）。

        服务端改版忽略 page 参数/网关劫持返回固定页时，旧实现 while True
        死循环：内存无界增长 + 对服务端无限请求。
        """
        records: List[Dict[str, Any]] = []
        page = 1
        first_page_head = None
        while True:
            result = self.gacha_records(pools=pools, page=page, limit=500)
            if result is None:
                return None
            data = result.get("data", {})
            if isinstance(data, dict):
                items = data.get("records") or data.get("data") or []
            elif isinstance(data, list):
                items = data
            else:
                items = []
            if not items:
                break
            if page == 1:
                first_page_head = items[0]
            elif items and items[0] == first_page_head:
                # 每页首条与第一页相同 = page 参数被忽略，按服务端异常终止
                break
            records.extend(items)
            page += 1
            if page > 200:  # 500 条/页 × 200 页远超任何真实体量
                break
        return records

    def bindings(
        self, user_identifier: str, client_type: str, provider: str
    ) -> Optional[Dict[str, Any]]:
        return _request(
            "GET", "/api/v1/bindings",
            params={"user_identifier": user_identifier, "client_type": client_type,
                    "provider": provider},
            api_key=self.api_key,
            framework_token=None,
        )


@dataclass(frozen=True)
class _QuerySpec:
    """终末地协议查询分发规格。"""

    handler: Callable[[EndfieldProtocolClient, Optional[str], Optional[str], Dict[str, Any]], Any]
    required: Tuple[str, ...] = ()
    missing_label: str = ""


def _role_server_spec(method: str) -> _QuerySpec:
    def _call(
        client: EndfieldProtocolClient,
        role_id: Optional[str],
        server_id: Optional[str],
        _kwargs: Dict[str, Any],
    ) -> Any:
        return getattr(client, method)(role_id or "", server_id or "")

    return _QuerySpec(
        handler=_call,
        required=("role_id", "server_id"),
        missing_label="role_id 或 server_id",
    )


def _bare_spec(method: str) -> _QuerySpec:
    def _call(
        client: EndfieldProtocolClient,
        _role_id: Optional[str],
        _server_id: Optional[str],
        _kwargs: Dict[str, Any],
    ) -> Any:
        return getattr(client, method)()

    return _QuerySpec(handler=_call)


def _query_card_detail(
    client: EndfieldProtocolClient,
    role_id: Optional[str],
    server_id: Optional[str],
    kwargs: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    return client.card_detail(role_id or "", server_id or "", kwargs.get("user_id", ""))


def _query_card_char(
    client: EndfieldProtocolClient,
    role_id: Optional[str],
    server_id: Optional[str],
    kwargs: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    return client.card_char(
        role_id or "",
        server_id or "",
        inst_id=kwargs.get("inst_id"),
        operator_id=kwargs.get("operator_id"),
        char_id=kwargs.get("char_id"),
    )


def _query_gacha_fetch(
    client: EndfieldProtocolClient,
    role_id: Optional[str],
    _server_id: Optional[str],
    _kwargs: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    return client.gacha_fetch(role_id or "")


def _query_gacha_records(
    client: EndfieldProtocolClient,
    _role_id: Optional[str],
    _server_id: Optional[str],
    kwargs: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    return client.gacha_records(
        pools=kwargs.get("pools", ""),
        page=int(kwargs.get("page", 1)),
        limit=int(kwargs.get("limit", 500)),
    )


def _query_gacha_global_stats(
    client: EndfieldProtocolClient,
    _role_id: Optional[str],
    _server_id: Optional[str],
    kwargs: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    return client.gacha_global_stats(
        pool_period=kwargs.get("pool_period"),
        provider=kwargs.get("provider"),
    )


def _query_all_gacha_records(
    client: EndfieldProtocolClient,
    _role_id: Optional[str],
    _server_id: Optional[str],
    kwargs: Dict[str, Any],
) -> Optional[List[Dict[str, Any]]]:
    return client.all_gacha_records(pools=kwargs.get("pools", ""))


def _query_bindings(
    client: EndfieldProtocolClient,
    _role_id: Optional[str],
    _server_id: Optional[str],
    kwargs: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    return client.bindings(
        kwargs.get("user_identifier", ""),
        kwargs.get("client_type", ""),
        kwargs.get("provider", ""),
    )


_QUERY_SPECS: Dict[str, _QuerySpec] = {
    "attendance": _role_server_spec("attendance"),
    "note": _role_server_spec("note"),
    "stamina": _role_server_spec("stamina"),
    "card_detail": _QuerySpec(
        handler=_query_card_detail,
        required=("role_id", "server_id", "user_id"),
        missing_label="role_id/server_id/user_id",
    ),
    "card_char": _QuerySpec(
        handler=_query_card_char,
        required=("role_id", "server_id"),
        missing_label="role_id 或 server_id",
    ),
    "spaceship": _role_server_spec("spaceship"),
    "domain": _role_server_spec("domain"),
    "achieve": _role_server_spec("achieve"),
    "search_chars": _bare_spec("search_chars"),
    "gacha_accounts": _bare_spec("gacha_accounts"),
    "gacha_fetch": _QuerySpec(
        handler=_query_gacha_fetch,
        required=("role_id",),
        missing_label="role_id",
    ),
    "gacha_records": _QuerySpec(handler=_query_gacha_records),
    "gacha_stats": _bare_spec("gacha_stats"),
    "gacha_global_stats": _QuerySpec(handler=_query_gacha_global_stats),
    "all_gacha_records": _QuerySpec(handler=_query_all_gacha_records),
    "bindings": _QuerySpec(handler=_query_bindings),
}


def perform_query(
    api_key: Optional[str],
    framework_token: Optional[str],
    role_id: Optional[str],
    server_id: Optional[str],
    query_type: str,
    **kwargs: Any,
) -> Optional[Dict[str, Any]]:
    """按 query_type 查表分发并执行 Endfield Protocol 接口请求。"""
    spec = _QUERY_SPECS.get(query_type)
    if spec is None:
        LOGGER.warning("[EndfieldProtocol] 未知查询类型: %s", query_type)
        return None

    values: Dict[str, Any] = {
        "role_id": role_id,
        "server_id": server_id,
        "user_id": kwargs.get("user_id", ""),
    }
    if spec.required and any(not values.get(key) for key in spec.required):
        LOGGER.warning("[EndfieldProtocol] %s 缺少 %s", query_type, spec.missing_label)
        return None

    client = EndfieldProtocolClient(api_key=api_key, framework_token=framework_token)
    return spec.handler(client, role_id, server_id, kwargs)
