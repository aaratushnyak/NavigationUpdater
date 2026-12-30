"""Pure Python client for Hyundai Motor Group (HMG) Navigation Update APIs."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatchcase
from typing import Any
from urllib.parse import quote

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
import httpx

BASE_URL = "https://api.map-care.com/api/v3"
BASE_URL_EU = "https://apieu.map-care.com/api/v3"
USER_AGENT = "curl/7.74.0-DEV"

AES_KEY = b"52ba1c9fbbba64d5c069436c07c9e74d"
AES_IV = b"c6a5a0c9f59f1a69"

BRAND_CODES: dict[str, str] = {
    "hyundai": "HM",
    "kia": "KM",
    "genesis": "GN",
}

SUPPORTED_BRANDS: tuple[str, ...] = tuple(BRAND_CODES.keys())

SUPPORTED_REGIONS: tuple[dict[str, str], ...] = (
    {"code": "AUTO", "label": "Auto (GeoIP)"},
    {"code": "EU", "label": "Europe (EU)"},
    {"code": "US", "label": "United States (US)"},
    {"code": "CA", "label": "Canada (CA)"},
    {"code": "KR", "label": "South Korea (KR)"},
    {"code": "AU", "label": "Australia (AU)"},
    {"code": "NZ", "label": "New Zealand (NZ)"},
    {"code": "ME", "label": "Middle East (ME)"},
    {"code": "BR", "label": "Brazil (BR)"},
    {"code": "MX", "label": "Mexico (MX)"},
    {"code": "IN", "label": "India (IN)"},
    {"code": "ID", "label": "Indonesia (ID)"},
    {"code": "SG", "label": "Singapore (SG)"},
    {"code": "JP", "label": "Japan (JP)"},
    {"code": "RU", "label": "Russia (RU)"},
    {"code": "TR", "label": "Turkey (TR)"},
)

# Language code required by `/api/v3/notice/{brand}/{region}/{lang}` when "EN" returns empty.
NOTICE_LANGS: dict[str, str] = {
    "IN": "E1",
    "ID": "E1",
    "SG": "E1",
    "TR": "TR",
    "JP": "JA",
    "KR": "KO",
}

EUROPEAN_ISO_CODES: frozenset[str] = frozenset(
    {
        # EU / EEA
        "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI",
        "FR", "GR", "HR", "HU", "IE", "IT", "LT", "LU", "LV", "MT",
        "NL", "PL", "PT", "RO", "SE", "SI", "SK", "IS", "LI", "NO",
        # Other European countries served by the EU updater portal
        "AD", "AL", "BA", "BY", "CH", "FO", "GB", "GG", "GI", "IM",
        "JE", "MC", "MD", "ME", "MK", "RS", "SM", "UA", "UK", "VA", "XK",
    }
)


class HmgApiError(RuntimeError):
    """Raised when an HMG Navigation Update API call fails."""


def _is_legacy_genesis(car: VehicleModel) -> bool:
    return (
        "genesis" in car.name.lower()
        or "genesis" in car.model.lower()
        or "genesis" in car.vcl_name.lower()
    )


def base_url_for_region(region: str) -> str:
    """Return the regional API base URL."""
    if region.upper() in ("EU", "RU", "TR"):
        return BASE_URL_EU
    return BASE_URL


def make_authorization_header(timestamp: datetime | None = None) -> str:
    """Build the AES-256-CBC encrypted Basic Authorization header."""
    dt = timestamp or datetime.now()
    plaintext = dt.strftime("%Y%m%d%H%M%S").encode("ascii")

    cipher = AES.new(AES_KEY, AES.MODE_CBC, iv=AES_IV)
    encrypted = cipher.encrypt(pad(plaintext, AES.block_size))

    return f"Basic {base64.b64encode(encrypted).decode('ascii')}"


@dataclass(frozen=True)
class ZipNamingScheme:
    """Split-zip filename generator matching HMG's server naming conventions."""

    kind: str  # "not_zip" | "not_split" | "legacy" | "standard"
    base_name: str = ""
    suffix: str = ""
    digits: int = 0
    count: int = 0

    @classmethod
    def parse(cls, first: str, last: str, count: int) -> ZipNamingScheme:
        if count == 0:
            return cls(kind="not_zip")
        if count == 1 and first == last:
            return cls(kind="not_split", base_name=first, count=1)

        if count > 1:
            digits = max(len(str(count)), 3)
            count_str = f"{count:0{digits}d}"
            if count_str in last:
                idx = last.rfind(count_str)
                prefix = last[:idx]
                suffix = last[idx + len(count_str) :]
                if (
                    len(prefix) + len(suffix) == len(first)
                    and first.startswith(prefix)
                    and first.endswith(suffix)
                ):
                    return cls(
                        kind="legacy",
                        base_name=prefix,
                        suffix=suffix,
                        digits=digits,
                        count=count,
                    )

            last_ext = f".z{count - 1:02d}"
            if first.endswith(".zip") and last.endswith(last_ext):
                base_first = first[: -len(".zip")]
                base_last = last[: -len(last_ext)]
                if base_first == base_last:
                    return cls(kind="standard", base_name=base_first, count=count)

        raise HmgApiError(f"Unknown split zip naming scheme: {first} -> {last} ({count})")

    def filename(self, index: int) -> str:
        if self.kind == "not_zip":
            return ""
        if self.kind == "not_split":
            return self.base_name
        if self.kind == "legacy":
            return f"{self.base_name}{index + 1:0{self.digits}d}{self.suffix}"
        if self.kind == "standard":
            if index == self.count - 1:
                return f"{self.base_name}.zip"
            return f"{self.base_name}.z{index + 1:02d}"
        raise HmgApiError(f"Invalid ZipNamingScheme kind: {self.kind}")


@dataclass(frozen=True)
class FileInfo:
    """Metadata for a single firmware file (composed of 1 or more split zips)."""

    crc32: int
    directory: str | None
    name: str
    size: int
    server_path: str
    version: str
    zip_count: int
    zip_size: int
    zip_naming: ZipNamingScheme

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> FileInfo:
        crc_signed = int(raw["fileCrc"])
        crc32 = crc_signed & 0xFFFFFFFF

        size = int(raw["fileSize"])
        if size < 0:
            size &= 0xFFFFFFFF

        zip_count = int(raw["zipFileCnt"])
        zip_size = int(raw["zipFileSize"])
        if zip_size < 0:
            zip_size &= 0xFFFFFFFF

        naming = ZipNamingScheme.parse(
            raw["zipFileFirstName"],
            raw["zipFileLastName"],
            zip_count,
        )
        dest_path = (raw.get("destPath") or "").strip("/")
        return cls(
            crc32=crc32,
            directory=dest_path or None,
            name=raw["fileName"],
            size=size,
            server_path=raw["filePath"],
            version=raw.get("version", ""),
            zip_count=zip_count,
            zip_size=zip_size,
            zip_naming=naming,
        )

    @property
    def is_split(self) -> bool:
        return self.zip_count > 0

    @property
    def download_count(self) -> int:
        return 1 if self.zip_count == 0 else self.zip_count

    @property
    def total_download_size(self) -> int:
        return self.size if self.zip_count == 0 else self.zip_size

    def download_name(self, index: int) -> str:
        if self.zip_naming.kind == "not_zip":
            return self.name
        return self.zip_naming.filename(index)

    def remote_path(self, index: int) -> str:
        directory = self.server_path.strip("/")
        path = f"{directory}/{self.download_name(index)}"
        return quote(path, safe="/")


@dataclass(frozen=True)
class FirmwareInfo:
    """Full firmware manifest returned by `/car/download/<code>`."""

    size: int
    base_url: str
    update_version: str
    files: list[FileInfo]

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> FirmwareInfo:
        env = data["environment"]
        raw_size = env.get("downloadFileSize") or "0"
        return cls(
            size=int(raw_size),
            base_url=env["downloadRootPath"].rstrip("/"),
            update_version=env.get("updateVersion", ""),
            files=[FileInfo.from_api(item) for item in data["files"]],
        )


@dataclass(frozen=True)
class VehicleModel:
    """Normalized vehicle entry returned by `/car/list`."""

    model: str  # destPath (unique ID)
    name: str  # dvcName (marketing name)
    vcl_name: str
    version: str
    versions: list[str]
    sw_ver_idxs: list[str]
    brand: str
    brand_code: str
    region: str
    download_code: str
    mcode: str
    platform_code: str = ""

    def matches_sw_version(self, sw_ver: str) -> bool:
        """Return True if `sw_ver` matches any `swVerIdxs` glob pattern or known version."""
        needle = sw_ver.strip().upper()
        if not needle:
            return False
        for pattern in self.sw_ver_idxs:
            if fnmatchcase(needle, pattern.upper()):
                return True
        return any(needle == v.upper() for v in self.versions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "name": self.name,
            "vcl_name": self.vcl_name,
            "version": self.version,
            "versions": self.versions,
            "sw_ver_idxs": self.sw_ver_idxs,
            "brand": self.brand,
            "region": self.region,
            "download_code": self.download_code,
            "mcode": self.mcode,
            "platform_code": self.platform_code,
        }


@dataclass(frozen=True)
class NoticeItem:
    """Official release note / announcement from `/api/v3/notice`."""

    title: str
    pub_date: str
    notice_url: str
    notice_list_url: str

    def to_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "pub_date": self.pub_date,
            "notice_url": self.notice_url,
            "notice_list_url": self.notice_list_url,
        }


class HmgClient:
    """Async HTTP client for HMG's map-care API."""

    def __init__(self, http_client: httpx.AsyncClient | None = None, timeout: float = 60.0) -> None:
        self._external_client = http_client is not None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )

    async def __aenter__(self) -> HmgClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        if not self._external_client:
            await self._client.aclose()

    async def _request_json(
        self,
        method: str,
        url: str,
        *,
        auth: bool = False,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers: dict[str, str] = {"User-Agent": USER_AGENT}
        if auth:
            headers["Authorization"] = make_authorization_header()

        response = await self._client.request(method, url, headers=headers, json=json_body)
        response.raise_for_status()
        payload = response.json()

        resp_code = str(payload.get("respCode", ""))
        if resp_code.isdigit() and int(resp_code) == 0:
            return payload["data"]

        raise HmgApiError(f"HMG API error {resp_code}: {payload.get('respMsg', 'Unknown error')}")

    async def get_region(self) -> str:
        data = await self._request_json("GET", f"{BASE_URL}/region/status/KR")
        region = str(data["region"]).upper()
        if region in EUROPEAN_ISO_CODES:
            return "EU"
        return region

    async def get_guid(self, region: str) -> str:
        url = f"{base_url_for_region(region)}/guid/{region}"
        data = await self._request_json("GET", url)
        return str(data["guid"])

    async def resolve_region(self, region: str) -> str:
        if not region or region.upper() == "AUTO":
            return await self.get_region()
        return region.upper()

    async def _fetch_brand_cars(
        self, normalized_brand: str, brand_code: str, resolved_region: str
    ) -> list[VehicleModel]:
        guid = await self.get_guid(resolved_region)
        url = f"{base_url_for_region(resolved_region)}/car/list"
        body = {
            "brand": brand_code,
            "guid": guid,
            "region": resolved_region,
            "userId": "",
            "userPw": "",
            "userType": "U",
        }
        data = await self._request_json("POST", url, auth=True, json_body=body)

        models: list[VehicleModel] = []
        for car in data.get("cars", []):
            sw_vers = [str(v) for v in car.get("swVers", []) if v]
            if not sw_vers:
                continue
            sw_ver_idxs = [str(p) for p in car.get("swVerIdxs", []) if p]
            dvc_name = " ".join(str(car.get("dvcName", "")).split())
            models.append(
                VehicleModel(
                    model=car["destPath"],
                    name=dvc_name or car["destPath"],
                    vcl_name=car.get("vclName", ""),
                    version=sw_vers[0],
                    versions=sw_vers,
                    sw_ver_idxs=sw_ver_idxs,
                    brand=normalized_brand,
                    brand_code=brand_code,
                    region=resolved_region,
                    download_code=car["downloadCode"],
                    mcode=str(car.get("mcode", "")),
                    platform_code=str(car.get("platformCode", "")),
                )
            )
        return models

    async def get_cars(self, brand: str, region: str = "AUTO") -> list[VehicleModel]:
        normalized_brand = brand.lower().strip()
        if normalized_brand not in BRAND_CODES:
            raise ValueError(f"Unsupported brand: {brand}")

        resolved_region = await self.resolve_region(region)
        if normalized_brand == "hyundai":
            hm_cars = await self._fetch_brand_cars("hyundai", BRAND_CODES["hyundai"], resolved_region)
            return [c for c in hm_cars if not _is_legacy_genesis(c)]

        if normalized_brand == "genesis":
            gn_cars = await self._fetch_brand_cars("genesis", BRAND_CODES["genesis"], resolved_region)
            hm_cars = await self._fetch_brand_cars("hyundai", BRAND_CODES["hyundai"], resolved_region)
            legacy_genesis = [c for c in hm_cars if _is_legacy_genesis(c)]
            return gn_cars + legacy_genesis

        return await self._fetch_brand_cars(
            normalized_brand, BRAND_CODES[normalized_brand], resolved_region
        )

    async def get_notices(
        self, brand: str, region: str = "AUTO", lang: str | None = None
    ) -> list[NoticeItem]:
        normalized_brand = brand.lower().strip()
        if normalized_brand not in BRAND_CODES:
            raise ValueError(f"Unsupported brand: {brand}")

        brand_code = BRAND_CODES[normalized_brand]
        resolved_region = await self.resolve_region(region)
        resolved_lang = (
            lang.upper().strip() if lang else NOTICE_LANGS.get(resolved_region, "EN")
        )
        url = f"{base_url_for_region(resolved_region)}/notice/{brand_code}/{resolved_region}/{resolved_lang}"
        data = await self._request_json("GET", url, auth=True)
        if not isinstance(data, list):
            return []
        return [
            NoticeItem(
                title=str(item.get("title", "")).strip(),
                pub_date=str(item.get("pubDate", "")).strip(),
                notice_url=str(item.get("noticeUrl", "")).strip(),
                notice_list_url=str(item.get("noticeListUrl", "")).strip(),
            )
            for item in data
            if isinstance(item, dict) and item.get("title")
        ]

    async def get_firmware_info(self, region: str, download_code: str) -> FirmwareInfo:
        url = f"{base_url_for_region(region)}/car/download/{download_code}"
        data = await self._request_json("GET", url, auth=True)
        return FirmwareInfo.from_api(data)
