#!/usr/bin/env python3
"""USGS Landsat 数据检索与下载脚本（M2M API）。"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests
from requests import Session
from tabulate import tabulate
from tqdm import tqdm

API_BASE = "https://m2m.cr.usgs.gov/api/api/json/stable"
DEFAULT_DATASET = "landsat_ot_c2_l2"


class M2MError(RuntimeError):
    """USGS M2M API 调用错误。"""


class USGSM2MClient:
    def __init__(self, username: str, password: str, timeout: int = 60) -> None:
        self.username = username
        self.password = password
        self.timeout = timeout
        self.session: Session = requests.Session()
        self.api_key: str | None = None

    def _post(self, endpoint: str, payload: dict[str, Any]) -> Any:
        url = f"{API_BASE}/{endpoint}"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["X-Auth-Token"] = self.api_key

        resp = self.session.post(url, json=payload, headers=headers, timeout=self.timeout)
        resp.raise_for_status()
        body = resp.json()
        if body.get("errorCode"):
            raise M2MError(f"{body.get('errorCode')}: {body.get('errorMessage')}")
        return body.get("data")

    def login(self) -> None:
        data = self._post("login", {"username": self.username, "password": self.password})
        if not data:
            raise M2MError("登录失败：未获取到 API KEY")
        self.api_key = data

    def logout(self) -> None:
        try:
            if self.api_key:
                self._post("logout", {})
        finally:
            self.api_key = None
            self.session.close()

    def scene_search(
        self,
        dataset_name: str,
        bbox: tuple[float, float, float, float],
        start_date: str,
        end_date: str,
        max_cloud: float,
        max_results: int,
    ) -> list[dict[str, Any]]:
        min_lon, min_lat, max_lon, max_lat = bbox
        payload = {
            "datasetName": dataset_name,
            "maxResults": max_results,
            "startingNumber": 1,
            "sortDirection": "DESC",
            "sortField": "acquisitionDate",
            "sceneFilter": {
                "spatialFilter": {
                    "filterType": "mbr",
                    "lowerLeft": {"longitude": min_lon, "latitude": min_lat},
                    "upperRight": {"longitude": max_lon, "latitude": max_lat},
                },
                "acquisitionFilter": {"start": start_date, "end": end_date},
                "cloudCoverFilter": {
                    "max": max_cloud,
                    "includeUnknown": False,
                    "min": 0,
                },
            },
        }
        data = self._post("scene-search", payload)
        return data.get("results", []) if data else []

    def download_options(self, dataset_name: str, entity_ids: list[str]) -> list[dict[str, Any]]:
        payload = {"datasetName": dataset_name, "entityIds": entity_ids}
        data = self._post("download-options", payload)
        return data or []

    def request_downloads(
        self,
        downloads: list[dict[str, str]],
        label: str,
        dataset_name: str,
    ) -> dict[str, Any]:
        payload = {
            "downloads": downloads,
            "label": label,
            "datasetName": dataset_name,
            "returnAvailable": True,
        }
        return self._post("download-request", payload) or {}

    def retrieve_downloads(self, label: str) -> dict[str, Any]:
        return self._post("download-retrieve", {"label": label}) or {}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="USGS Landsat 数据检索与下载脚本")
    parser.add_argument("--username", default=os.getenv("USGS_USERNAME"), help="USGS 用户名")
    parser.add_argument("--password", default=os.getenv("USGS_PASSWORD"), help="USGS 密码")

    parser.add_argument(
        "--bbox",
        nargs=4,
        type=float,
        metavar=("MIN_LON", "MIN_LAT", "MAX_LON", "MAX_LAT"),
        required=True,
        help="检索范围（经纬度最小外接矩形）",
    )
    parser.add_argument("--start-date", required=True, help="开始日期，格式 YYYY-MM-DD")
    parser.add_argument("--end-date", required=True, help="结束日期，格式 YYYY-MM-DD")
    parser.add_argument("--max-cloud", type=float, default=20, help="最大云量百分比，默认 20")
    parser.add_argument("--dataset", default=DEFAULT_DATASET, help=f"数据集名称，默认 {DEFAULT_DATASET}")

    parser.add_argument("--input-folder", default="./input", help="输入文件夹（预留参数，便于流程统一）")
    parser.add_argument("--output-folder", default="./output", help="下载输出文件夹")

    parser.add_argument("--search-limit", type=int, default=50, help="最多显示多少条搜索结果")
    parser.add_argument("--download-count", type=int, default=None, help="下载条数（默认交互式输入）")
    parser.add_argument("--poll-interval", type=int, default=15, help="轮询下载链接间隔（秒）")
    return parser.parse_args()


def validate_dates(start_date: str, end_date: str) -> None:
    try:
        start = dt.datetime.strptime(start_date, "%Y-%m-%d")
        end = dt.datetime.strptime(end_date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("日期格式必须为 YYYY-MM-DD") from exc
    if start > end:
        raise ValueError("开始日期不能晚于结束日期")


def choose_download_count(total: int, cli_count: int | None) -> int:
    if total <= 0:
        return 0
    if cli_count is not None:
        return max(0, min(cli_count, total))

    while True:
        raw = input(f"请输入需要下载的数据条数 (1-{total}): ").strip()
        if not raw.isdigit():
            print("请输入整数。")
            continue
        n = int(raw)
        if 1 <= n <= total:
            return n
        print("超出范围，请重新输入。")


def print_search_results(results: list[dict[str, Any]]) -> None:
    rows = []
    for i, item in enumerate(results, start=1):
        rows.append(
            [
                i,
                item.get("displayId") or item.get("entityId"),
                item.get("entityId"),
                item.get("temporalCoverage", {}).get("startDate", "")[:10],
                item.get("cloudCover", "N/A"),
            ]
        )
    print(tabulate(rows, headers=["序号", "产品ID", "EntityID", "采集日期", "云量(%)"], tablefmt="github"))


def pick_download_products(options: list[dict[str, Any]], entity_ids: set[str]) -> list[dict[str, str]]:
    picks: list[dict[str, str]] = []
    seen_entities: set[str] = set()

    for option in options:
        entity_id = option.get("entityId")
        if entity_id not in entity_ids or entity_id in seen_entities:
            continue
        available = option.get("available") or option.get("downloadSystem") is not None
        if not available:
            continue
        product_id = option.get("id")
        if not product_id:
            continue
        picks.append({"entityId": entity_id, "productId": product_id})
        seen_entities.add(entity_id)

    return picks


def download_file(url: str, target: Path) -> None:
    with requests.get(url, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0))
        chunk_size = 1024 * 1024
        with (
            open(target, "wb") as f,
            tqdm(total=total, unit="B", unit_scale=True, desc=target.name) as bar,
        ):
            for chunk in resp.iter_content(chunk_size=chunk_size):
                if chunk:
                    f.write(chunk)
                    bar.update(len(chunk))


def main() -> int:
    args = parse_args()

    if not args.username or not args.password:
        print("错误：请通过 --username/--password 或环境变量 USGS_USERNAME/USGS_PASSWORD 提供账号密码")
        return 1

    try:
        validate_dates(args.start_date, args.end_date)
    except ValueError as exc:
        print(f"参数错误：{exc}")
        return 1

    input_dir = Path(args.input_folder)
    output_dir = Path(args.output_folder)
    input_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    client = USGSM2MClient(args.username, args.password)

    try:
        print("正在登录 USGS M2M API...")
        client.login()

        print("正在搜索场景...")
        results = client.scene_search(
            dataset_name=args.dataset,
            bbox=tuple(args.bbox),
            start_date=args.start_date,
            end_date=args.end_date,
            max_cloud=args.max_cloud,
            max_results=args.search_limit,
        )

        if not results:
            print("未找到符合条件的数据。")
            return 0

        print(f"找到 {len(results)} 条结果：")
        print_search_results(results)

        n_download = choose_download_count(len(results), args.download_count)
        chosen = results[:n_download]
        if not chosen:
            print("未选择任何数据下载。")
            return 0

        entity_ids = [item["entityId"] for item in chosen if item.get("entityId")]
        entity_id_set = set(entity_ids)

        print("正在获取下载产品选项...")
        options = client.download_options(args.dataset, entity_ids)
        downloads = pick_download_products(options, entity_id_set)

        if not downloads:
            print("这些场景没有可用下载产品，请尝试调整 dataset 或时间范围。")
            return 1

        label = f"landsat-download-{int(time.time())}"
        print("正在请求下载链接...")
        req_result = client.request_downloads(downloads, label, args.dataset)

        available = req_result.get("availableDownloads", [])
        preparing = req_result.get("preparingDownloads", [])

        while preparing:
            print(f"仍有 {len(preparing)} 个文件在准备中，{args.poll_interval} 秒后重试...")
            time.sleep(args.poll_interval)
            retrieved = client.retrieve_downloads(label)
            available = retrieved.get("available", available)
            preparing = retrieved.get("requested", [])

        if not available:
            print("未获取到可下载链接。")
            return 1

        print(f"开始下载 {len(available)} 个文件到 {output_dir.resolve()} ...")
        for item in available:
            url = item.get("url")
            if not url:
                continue
            filename = item.get("downloadFileName") or Path(url.split("?")[0]).name
            target = output_dir / filename
            download_file(url, target)
            print(f"下载完成：{target}")

        print("全部下载完成。")
        return 0

    except (requests.RequestException, M2MError, KeyError) as exc:
        print(f"运行失败：{exc}")
        return 1
    finally:
        client.logout()


if __name__ == "__main__":
    sys.exit(main())
