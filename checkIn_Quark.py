"""Quark cloud-drive daily sign-in.

The script accepts one or more account entries from ``COOKIE_QUARK``. Accounts
may be separated by a newline or ``&&``. Both the legacy kps/sign/vcode format
and the newer captured-URL format are supported. Newer captured URLs name the
parameters ``kps_wg``/``sign_wg`` instead of ``kps``/``sign``; when a captured
URL is present, that complete URL is used exactly as captured first, without
renaming or reconstructing any parameters.  Only if Quark rejects it with
HTTP 401 (``require login [guest]``) does the script fall back to the same
credentials under their legacy ``kps``/``sign`` names.
"""

from __future__ import annotations

import os
import random
import re
import sys
import time
from typing import Callable
from urllib.parse import unquote, urlparse

import requests


INFO_URL = "https://drive-m.quark.cn/1/clouddrive/capacity/growth/info"
SIGN_URL = "https://drive-m.quark.cn/1/clouddrive/capacity/growth/sign"
REQUIRED_PARAMS = ("kps", "sign", "vcode")
# Newer Quark URLs carry the same credentials under ``_wg`` names: ``kps``
# falls back to ``kps_wg`` and ``sign`` to ``sign_wg`` when parsing.
PARAM_ALIASES = {
    "kps": ("kps", "kps_wg"),
    "sign": ("sign", "sign_wg"),
    "vcode": ("vcode", "vcode_wg"),
}


class ConfigError(ValueError):
    """Raised when COOKIE_QUARK is missing or malformed."""


class QuarkAPIError(RuntimeError):
    """Raised when the Quark API cannot complete a sign-in operation."""


def send(title: str, message: str) -> None:
    """Print a notification-compatible summary."""
    print(f"{title}:\n{message}")


def split_account_entries(raw_value: str | None) -> list[str]:
    """Split COOKIE_QUARK into non-empty account entries."""
    if not raw_value or not raw_value.strip():
        raise ConfigError("未配置 COOKIE_QUARK，或变量内容为空")
    entries = [entry.strip() for entry in re.split(r"\r?\n|&&", raw_value)]
    entries = [entry for entry in entries if entry]
    if not entries:
        raise ConfigError("COOKIE_QUARK 中没有可用的账号配置")
    return entries


def extract_params(url: str) -> dict[str, str]:
    """Extract the credentials used by the mobile growth API from a URL."""
    # Quark credentials may contain literal "+" characters.  parse_qs() treats
    # "+" as a space (application/x-www-form-urlencoded semantics), which
    # corrupts newer captured URLs.  Split the raw query ourselves and apply
    # percent-decoding only, preserving literal plus signs exactly as captured.
    query: dict[str, str] = {}
    for part in urlparse(url).query.split("&"):
        if not part:
            continue
        key, separator, value = part.partition("=")
        if not separator:
            value = ""
        key = unquote(key)
        if key not in query:
            query[key] = unquote(value)
    return {
        name: next((query[alias] for alias in aliases if query.get(alias)), "")
        for name, aliases in PARAM_ALIASES.items()
    }


def parse_account(entry: str, index: int) -> dict[str, str]:
    """Parse and validate one account entry."""
    account: dict[str, str] = {}
    for field in entry.split(";"):
        field = field.strip()
        if not field:
            continue
        if field.lower().startswith(("http://", "https://")):
            # A bare captured URL, without a ``url=`` prefix.
            account["url"] = field
            continue
        if "=" not in field:
            raise ConfigError(f"第 {index} 个账号存在无效字段：{field}")
        key, value = field.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        for name, aliases in PARAM_ALIASES.items():
            if key in aliases:
                # Keep the original ``_wg`` name as well, so a field-only
                # entry can be sent back with the names it was captured
                # with instead of being renamed to kps/sign/vcode.
                account[key] = value
                key = name
                break
        if not key:
            raise ConfigError(f"第 {index} 个账号存在空字段名")
        account[key] = value
    if account.get("url"):
        for key, value in extract_params(account["url"]).items():
            if value and not account.get(key):
                account[key] = value
    # With a captured URL the request replays that URL as provided, so
    # ``vcode`` is not required separately; newer URLs may only carry
    # ``kps_wg``/``sign_wg``.  The field-only format still needs all three.
    required_params = ("kps", "sign") if account.get("url") else REQUIRED_PARAMS
    missing = [key for key in required_params if not account.get(key)]
    if missing:
        raise ConfigError(
            f"第 {index} 个账号缺少必要参数：{', '.join(missing)}"
        )
    account.setdefault("user", f"账号{index}")
    return account


def describe_account_format(account: dict[str, str]) -> str:
    """Describe an account's format using parameter names only, never values."""
    if account.get("url"):
        names = [
            part.split("=", 1)[0]
            for part in urlparse(account["url"]).query.split("&")
            if part
        ]
        return f"完整抓包网址（参数名：{', '.join(names)}）"
    names = sorted(key for key in account if key != "user")
    return f"字段参数（{', '.join(names)}）"


def _api_error_message(payload: dict, fallback: str) -> str:
    message = payload.get("message") or payload.get("msg")
    code = payload.get("code")
    if message:
        return str(message)
    if code is not None:
        return f"{fallback}（code={code}）"
    return fallback


class Quark:
    """Small client for Quark's mobile growth endpoints."""

    def __init__(
        self,
        account: dict[str, str],
        session: requests.Session | None = None,
        timeout: int = 20,
    ) -> None:
        self.account = account
        self._auth_mode: str | None = None
        if session is None:
            session = requests.Session()
            session.headers.update(
                {
                    "User-Agent": (
                        "Mozilla/5.0 (Linux; Android 13; zh-cn) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/116.0.0.0 Mobile Safari/537.36"
                    ),
                    "Accept": "application/json",
                    "Referer": "https://pan.quark.cn/",
                }
            )
        self.session = session
        self.timeout = timeout

    @staticmethod
    def convert_bytes(value: int | float) -> str:
        units = ("B", "KB", "MB", "GB", "TB", "PB", "EB", "ZB", "YB")
        size = float(value)
        unit_index = 0
        while size >= 1024 and unit_index < len(units) - 1:
            size /= 1024
            unit_index += 1
        return f"{size:.2f} {units[unit_index]}"

    def _params(self) -> dict[str, str]:
        params = {"pr": "ucpro", "fr": "android"}
        for aliases in PARAM_ALIASES.values():
            # Prefer the newer ``_wg`` name when the entry was captured
            # with it; fall back to the legacy name otherwise.
            for alias in reversed(aliases):
                if self.account.get(alias):
                    params[alias] = self.account[alias]
                    break
        return params

    def _canonical_params(self) -> dict[str, str]:
        """Credentials under legacy kps/sign/vcode names, from kps_wg/sign_wg."""
        captured_query: dict[str, str] = {}
        captured_url = self.account.get("url", "").strip()
        if captured_url:
            for part in urlparse(captured_url).query.split("&"):
                key, separator, value = part.partition("=")
                if separator and key not in captured_query:
                    captured_query[unquote(key)] = unquote(value)
        extracted = extract_params(captured_url) if captured_url else {}
        params = {
            "pr": captured_query.get("pr") or "ucpro",
            "fr": captured_query.get("fr") or "android",
        }
        for name in REQUIRED_PARAMS:
            value = self.account.get(name) or extracted.get(name)
            if value:
                params[name] = value
        for extra in ("kp", "kps_ext"):
            if captured_query.get(extra):
                params[extra] = captured_query[extra]
        return params

    def _captured_url(self, endpoint_name: str, swap_path: bool = False) -> str:
        """Return the captured URL from the secret for a growth request.

        The complete URL is used exactly as captured for the info query:
        scheme, host, path and the entire query string (``kps_wg``,
        ``sign_wg`` and every other captured parameter, in its original
        encoding and order) pass through verbatim, with no parameters
        renamed or reconstructed.  For the sign request (or when
        ``swap_path`` is set) only the final path segment changes to the
        endpoint name (``.../growth/reward`` becomes ``.../growth/info``
        or ``.../growth/sign``), keeping the captured prefix and query
        string untouched.
        """
        captured_url = self.account["url"].strip()
        if endpoint_name == "info" and not swap_path:
            return captured_url
        captured = urlparse(captured_url)
        path = captured.path.rstrip("/")
        for suffix in ("/info", "/reward", "/sign"):
            if path.endswith(suffix):
                path = path[: -len(suffix)] + "/" + endpoint_name
                break
        else:
            path = urlparse(INFO_URL if endpoint_name == "info" else SIGN_URL).path
        return captured._replace(path=path, fragment="").geturl()

    def _growth_request(self, method: str, endpoint_url: str, **kwargs) -> dict:
        captured_url = self.account.get("url", "").strip()
        endpoint_name = endpoint_url.rsplit("/", 1)[-1]
        variants: list[tuple[str, str, dict]] = []
        if captured_url and urlparse(captured_url).query:
            # 1. The complete captured URL, exactly as provided.
            variants.append(("captured", self._captured_url(endpoint_name), {}))
            # 2. Same captured prefix and query, endpoint segment swapped.
            variants.append(
                ("captured_path", self._captured_url(endpoint_name, swap_path=True), {})
            )
            # 3. Legacy endpoint with kps/sign/vcode names (from _wg).
            variants.append(
                ("canonical", endpoint_url, {"params": self._canonical_params()})
            )
        else:
            variants.append(("params", endpoint_url, {"params": self._params()}))
        # Drop duplicates, then try the mode that already worked first.
        seen: set[tuple[str, tuple]] = set()
        unique_variants = []
        for mode, url, extra in variants:
            key = (url, tuple(sorted(extra.get("params", {}).items())))
            if key not in seen:
                seen.add(key)
                unique_variants.append((mode, url, extra))
        unique_variants.sort(key=lambda item: item[0] != self._auth_mode)
        labels = {
            "captured": "抓包网址原样",
            "captured_path": "抓包网址换端点",
            "canonical": "kps/sign 参数",
            "params": "字段参数",
        }
        for position, (mode, url, extra) in enumerate(unique_variants):
            try:
                payload = self._request(method, url, **extra, **kwargs)
            except QuarkAPIError as exc:
                is_last = position == len(unique_variants) - 1
                if is_last or not any(code in str(exc) for code in ("HTTP 401", "HTTP 403", "HTTP 404")):
                    raise
                print(f"⚠️ {labels[mode]}方式失败（{exc}），尝试下一种方式")
                continue
            if self._auth_mode != mode:
                print(f"✅ 使用{labels[mode]}方式请求成功")
            self._auth_mode = mode
            return payload
        raise QuarkAPIError("签到请求失败")

    def _request(self, method: str, url: str, **kwargs) -> dict:
        stage = "查询签到状态" if method == "GET" else "提交签到"
        attempts = 3 if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            started = time.monotonic()
            try:
                response = self.session.request(method, url, timeout=self.timeout, **kwargs)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise QuarkAPIError(f"{stage}返回格式异常")
                return payload
            except (requests.Timeout, requests.ConnectionError) as exc:
                print(f"⚠️ {stage}第 {attempt}/{attempts} 次失败：{type(exc).__name__}，耗时 {time.monotonic()-started:.1f}s")
                if attempt == attempts:
                    raise QuarkAPIError(f"{stage}网络失败（{type(exc).__name__}）") from exc
                time.sleep(2 ** (attempt - 1) + random.uniform(0, 1))
            except requests.RequestException as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if method == "GET" and status in (429, 500, 502, 503, 504) and attempt < attempts:
                    time.sleep(2 ** (attempt - 1) + random.uniform(0, 1))
                    continue
                detail = ""
                try:
                    body = exc.response.json() if exc.response is not None else None
                except ValueError:
                    body = None
                if isinstance(body, dict):
                    detail = _api_error_message(body, "")[:200]
                suffix = f"：{detail}" if detail else ""
                raise QuarkAPIError(
                    f"{stage}请求失败（HTTP {status or 'unknown'}{suffix}）"
                ) from exc
            except ValueError as exc:
                raise QuarkAPIError(f"{stage}返回了无法解析的数据") from exc
        raise QuarkAPIError(f"{stage}重试耗尽")

    def get_growth_info(self) -> dict:
        payload = self._growth_request("GET", INFO_URL)
        data = payload.get("data")
        if not isinstance(data, dict):
            raise QuarkAPIError(_api_error_message(payload, "获取成长信息失败"))
        return data

    def get_growth_sign(self) -> int | float:
        payload = self._growth_request(
            "POST",
            SIGN_URL,
            json={"sign_cyclic": True},
        )
        data = payload.get("data")
        if not isinstance(data, dict) or "sign_daily_reward" not in data:
            raise QuarkAPIError(_api_error_message(payload, "签到失败"))
        return data["sign_daily_reward"]

    def do_sign(self) -> str:
        growth_info = self.get_growth_info()
        cap_sign = growth_info.get("cap_sign")
        if not isinstance(cap_sign, dict):
            raise QuarkAPIError("成长信息中缺少 cap_sign 字段")
        user = self.account["user"]
        vip_label = "88VIP" if growth_info.get("88VIP") else "普通用户"
        total_capacity = growth_info.get("total_capacity", 0)
        composition = growth_info.get("cap_composition") or {}
        accumulated = composition.get("sign_reward", 0)
        progress = cap_sign.get("sign_progress", "?")
        target = cap_sign.get("sign_target", "?")
        lines = [
            f"{vip_label} {user}",
            f"💾 网盘总容量：{self.convert_bytes(total_capacity)}，"
            f"签到累计容量：{self.convert_bytes(accumulated)}",
        ]
        if cap_sign.get("sign_daily"):
            reward = cap_sign.get("sign_daily_reward", 0)
            lines.append(
                f"✅ 今日已签到 +{self.convert_bytes(reward)}，"
                f"连签进度（{progress}/{target}）"
            )
        else:
            try:
                reward = self.get_growth_sign()
            except QuarkAPIError as exc:
                if "网络失败" not in str(exc):
                    raise
                print("⚠️ POST 结果不确定，重新查询签到状态")
                verified = self.get_growth_info().get("cap_sign")
                if not isinstance(verified, dict) or not verified.get("sign_daily"):
                    raise QuarkAPIError("未确认签到成功，等待定时补签") from exc
                reward = verified.get("sign_daily_reward", 0)
                lines.append("✅ 复查确认今日已签到")
                return "\n".join(lines)
            next_progress = progress + 1 if isinstance(progress, int) else "?"
            lines.append(
                f"✅ 签到成功 +{self.convert_bytes(reward)}，"
                f"连签进度（{next_progress}/{target}）"
            )
        return "\n".join(lines)


def main(
    cookie_value: str | None = None,
    quark_factory: Callable[[dict[str, str]], Quark] | None = None,
) -> int:
    """Run every configured account and return a process-compatible exit code."""
    print("----------夸克网盘开始签到----------")
    if cookie_value is None:
        cookie_value = os.getenv("COOKIE_QUARK")
    quark_factory = quark_factory or Quark
    try:
        entries = split_account_entries(cookie_value)
    except ConfigError as exc:
        print(f"❌ {exc}")
        return 2
    print(f"✅ 检测到共 {len(entries)} 个夸克账号\n")
    results: list[str] = []
    failures = 0
    for index, entry in enumerate(entries, start=1):
        heading = f"🙍🏻‍♂️ 第 {index} 个账号"
        try:
            account = parse_account(entry, index)
            print(f"账号格式：{describe_account_format(account)}")
            result = quark_factory(account).do_sign()
            results.append(f"{heading}\n{result}")
        except (ConfigError, QuarkAPIError, KeyError, TypeError, ValueError) as exc:
            failures += 1
            results.append(f"{heading}\n❌ {exc}")
        except Exception as exc:  # Keep later accounts running on unexpected errors.
            failures += 1
            results.append(f"{heading}\n❌ 未知错误：{type(exc).__name__}")
    summary = "\n\n".join(results)
    send("夸克自动签到", summary)
    print(
        f"\n----------执行完毕：成功 {len(entries) - failures}，失败 {failures}----------"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
