#!/usr/bin/env python3
"""
Landsat 多源数据下载器 (支持 AWS, MPC, GEE)
功能:
- 多数据源支持：AWS S3 Open Data, Microsoft Planetary Computer, Google Earth Engine
- 断点续传：支持中断后继续下载
- 并发控制：可配置最大线程数，避免被服务器封禁
- 智能重试：网络错误自动重试
- 进度显示：实时下载进度条
- 元数据保存：自动保存 JSON 格式的元数据

作者: AI Assistant
版本: 2.0.0
"""

import os
import sys
import json
import time
import hashlib
import argparse
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Tuple, Any
import threading

# 第三方库导入检查
try:
    import requests
    from tqdm import tqdm
except ImportError:
    print("错误: 缺少依赖库，请运行: pip install requests tqdm")
    sys.exit(1)

# 可选库
BOTO3_AVAILABLE = False
try:
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    BOTO3_AVAILABLE = True
except ImportError:
    pass

MPC_AVAILABLE = False
try:
    import pystac_client
    import planetary_computer
    MPC_AVAILABLE = True
except ImportError:
    pass

EE_AVAILABLE = False
try:
    import ee
    EE_AVAILABLE = True
except ImportError:
    pass


class DownloadManager:
    """下载管理器，支持断点续传、并发控制和智能重试"""
    
    def __init__(
        self,
        output_dir: str = "./downloads",
        max_workers: int = 3,
        max_retries: int = 5,
        chunk_size: int = 8192,
        timeout: int = 30
    ):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.max_workers = max_workers
        self.max_retries = max_retries
        self.chunk_size = chunk_size
        self.timeout = timeout
        self._lock = threading.Lock()
        
    def _get_partial_file(self, filepath: Path) -> Path:
        """获取临时文件路径"""
        return filepath.with_suffix(filepath.suffix + '.part')
    
    def _get_hash_file(self, filepath: Path) -> Path:
        """获取哈希记录文件路径"""
        return filepath.with_suffix(filepath.suffix + '.hash')
    
    def download_file(
        self,
        url: str,
        filename: str,
        expected_size: Optional[int] = None,
        description: str = "Downloading"
    ) -> Tuple[bool, str]:
        """
        下载单个文件，支持断点续传
        
        Returns:
            (success: bool, message: str)
        """
        filepath = self.output_dir / filename
        partial_file = self._get_partial_file(filepath)
        
        # 检查是否已完整下载
        if filepath.exists():
            if expected_size is None or filepath.stat().st_size == expected_size:
                return True, f"已存在: {filename}"
            else:
                # 文件大小不匹配，重新下载
                filepath.unlink()
                if partial_file.exists():
                    partial_file.unlink()
        
        # 获取已下载的字节数
        start_pos = 0
        if partial_file.exists():
            start_pos = partial_file.stat().st_size
        
        headers = {}
        if start_pos > 0:
            headers['Range'] = f'bytes={start_pos}-'
        
        success = False
        last_error = ""
        
        for attempt in range(self.max_retries):
            try:
                response = requests.get(
                    url,
                    headers=headers,
                    stream=True,
                    timeout=self.timeout
                )
                response.raise_for_status()
                
                # 更新总大小
                total_size = start_pos + int(response.headers.get('content-length', 0))
                if expected_size is None:
                    expected_size = total_size
                
                mode = 'ab' if start_pos > 0 else 'wb'
                
                with open(partial_file, mode) as f:
                    with tqdm(
                        total=total_size,
                        initial=start_pos,
                        unit='B',
                        unit_scale=True,
                        unit_divisor=1024,
                        desc=f"{description}: {filename[:40]}"
                    ) as pbar:
                        for chunk in response.iter_content(chunk_size=self.chunk_size):
                            if chunk:
                                f.write(chunk)
                                pbar.update(len(chunk))
                
                # 下载完成，重命名文件
                partial_file.rename(filepath)
                
                # 验证文件大小
                if expected_size and filepath.stat().st_size != expected_size:
                    raise Exception(f"文件大小不匹配: 期望 {expected_size}, 实际 {filepath.stat().st_size}")
                
                success = True
                break
                
            except requests.exceptions.RequestException as e:
                last_error = str(e)
                wait_time = min(2 ** attempt, 30)  # 指数退避，最多等待30秒
                print(f"\n下载失败 (尝试 {attempt + 1}/{self.max_retries}): {last_error}")
                print(f"等待 {wait_time} 秒后重试...")
                time.sleep(wait_time)
            except Exception as e:
                last_error = str(e)
                print(f"\n发生错误 (尝试 {attempt + 1}/{self.max_retries}): {last_error}")
                time.sleep(2)
        
        if not success:
            # 清理部分文件
            if partial_file.exists():
                partial_file.unlink()
            return False, f"下载失败: {last_error}"
        
        return True, f"下载成功: {filename}"
    
    def download_multiple(
        self,
        tasks: List[Dict[str, Any]]
    ) -> Dict[str, Tuple[bool, str]]:
        """
        并发下载多个文件
        
        Args:
            tasks: 列表，每个元素为 {'url': str, 'filename': str, 'expected_size': int, 'description': str}
        
        Returns:
            字典：{filename: (success, message)}
        """
        results = {}
        
        if not tasks:
            return results
        
        # 限制并发数
        actual_workers = min(self.max_workers, len(tasks))
        
        with ThreadPoolExecutor(max_workers=actual_workers) as executor:
            future_to_task = {
                executor.submit(
                    self.download_file,
                    task['url'],
                    task['filename'],
                    task.get('expected_size'),
                    task.get('description', 'Downloading')
                ): task
                for task in tasks
            }
            
            for future in as_completed(future_to_task):
                task = future_to_task[future]
                filename = task['filename']
                try:
                    success, message = future.result()
                    results[filename] = (success, message)
                    status = "✓" if success else "✗"
                    print(f"[{status}] {message}")
                except Exception as e:
                    results[filename] = (False, str(e))
                    print(f"[✗] {filename}: {e}")
        
        return results


class AWSSource:
    """AWS S3 Open Data 数据源"""
    
    BUCKET_NAME = "landsatlook"
    REGION = "us-west-2"
    
    def __init__(self, use_boto3: bool = True):
        self.use_boto3 = use_boto3 and BOTO3_AVAILABLE
        if self.use_boto3:
            self.s3_client = boto3.client(
                's3',
                region_name=self.REGION,
                config=Config(signature_version=UNSIGNED)
            )
    
    def search(
        self,
        bbox: Optional[List[float]] = None,
        start_date: str = None,
        end_date: str = None,
        max_cloud: float = 100,
        sensor: str = "OLI_TIRS",
        limit: int = 10
    ) -> List[Dict]:
        """搜索 Landsat 场景（简化版，实际使用中建议先用其他工具获取 Scene ID）"""
        print("AWS S3 不支持直接空间搜索，请使用 --scene-id 直接下载")
        print("提示：可先通过 USGS EarthExplorer 或 MPC 获取 Scene ID")
        return []
    
    def get_download_url(self, scene_id: str, file_type: str = "tar.gz") -> Optional[str]:
        """生成 AWS S3 下载链接"""
        # 解析 Scene ID
        # 格式: LC09_L2SP_123032_20230609_02_T1 (新格式) 或 LC09_L2SR_123032_20230101_20230101_02_T1 (旧格式)
        parts = scene_id.split('_')
        if len(parts) < 5:
            print(f"无效的 Scene ID: {scene_id}")
            return None
        
        satellite = parts[0]  # LC08, LC09, LE07, LT05
        processing_level = parts[1]  # L2SP, L2SR, L1TP, etc.
        
        # 识别 Path/Row 和日期位置
        # 新格式 (L2SP): [0]LC09 [1]L2SP [2]123032 [3]20230609 [4]02 [5]T1
        # 旧格式 (L2SR): [0]LC09 [1]L2SR [2]123032 [3]20230101 [4]20230101 [5]02 [6]T1
        if processing_level in ['L2SP', 'L1TP', 'L1GT', 'L1GS']:
            # 新格式
            path_row = parts[2]
            date = parts[3]
        else:
            # 旧格式或其他
            path_row = parts[2]
            date = parts[3]
        
        if len(path_row) != 6 or not path_row.isdigit():
            print(f"无效的 Path/Row: {path_row} (来自 {scene_id})")
            return None
        
        if len(date) != 8 or not date.isdigit():
            print(f"无效的日期: {date} (来自 {scene_id})")
            return None
        
        year = date[:4]
        month = date[4:6]
        
        # 构建 S3 路径
        collection = "c2" if "L2" in scene_id or "T1" in scene_id or "T2" in scene_id else "c1"
        level = "level-2" if "L2" in scene_id or "L2SP" in scene_id else "level-1"
        
        s3_key = f"{satellite}/{collection}/{level}/{year}/{month}/{scene_id}"
        
        if file_type == "tar.gz":
            s3_key += f"/{scene_id}_MT.tar.gz"
        elif file_type == "json":
            s3_key += f"/{scene_id}_MT.json"
        else:
            # 特定波段
            band_map = {
                'B1': 'B1.TIF', 'B2': 'B2.TIF', 'B3': 'B3.TIF',
                'B4': 'B4.TIF', 'B5': 'B5.TIF', 'B6': 'B6.TIF',
                'B7': 'B7.TIF', 'B8': 'B8.TIF', 'B9': 'B9.TIF',
                'B10': 'B10.TIF', 'B11': 'B11.TIF',
                'QA_PIXEL': 'QA_PIXEL.TIF', 'QA_RADSAT': 'QA_RADSAT.TIF'
            }
            if file_type in band_map:
                s3_key += f"/{scene_id}_{band_map[file_type]}"
            else:
                print(f"未知的文件类型: {file_type}")
                return None
        
        if self.use_boto3:
            # 生成预签名 URL (有效期 1 小时)
            try:
                url = self.s3_client.generate_presigned_url(
                    'get_object',
                    Params={'Bucket': self.BUCKET_NAME, 'Key': s3_key},
                    ExpiresIn=3600
                )
                return url
            except Exception as e:
                print(f"AWS URL 生成失败: {e}")
                return None
        else:
            # HTTP 直链 (无需签名，公开数据)
            return f"https://{self.BUCKET_NAME}.s3.{self.REGION}.amazonaws.com/{s3_key}"
    
    def get_file_size(self, scene_id: str, file_type: str = "tar.gz") -> Optional[int]:
        """获取文件大小"""
        if not self.use_boto3:
            return None
        
        parts = scene_id.split('_')
        if len(parts) < 7:
            return None
        
        satellite = parts[0]
        path = parts[3][:3]
        row = parts[3][3:]
        date = parts[4]
        year = date[:4]
        month = date[4:6]
        
        collection = "c2" if "L2" in scene_id or "T1" in scene_id else "c1"
        level = "level-2" if "L2" in scene_id else "level-1"
        
        s3_key = f"{satellite}/{collection}/{level}/{year}/{month:0>2}/{scene_id}"
        
        if file_type == "tar.gz":
            s3_key += f"/{scene_id}_MT.tar.gz"
        
        try:
            response = self.s3_client.head_object(Bucket=self.BUCKET_NAME, Key=s3_key)
            return response['ContentLength']
        except Exception:
            return None


class MPCSource:
    """Microsoft Planetary Computer 数据源"""
    
    def __init__(self):
        if not MPC_AVAILABLE:
            raise ImportError("请安装: pip install pystac-client planetary-computer")
        
        self.catalog = pystac_client.Client.open(
            "https://planetarycomputer.microsoft.com/api/stac/v1",
            modifier=planetary_computer.sign_inplace
        )
    
    def search(
        self,
        bbox: Optional[List[float]] = None,
        start_date: str = None,
        end_date: str = None,
        max_cloud: float = 100,
        sensor: str = "landsat-c2-l2",
        limit: int = 10
    ) -> List[Dict]:
        """搜索 Landsat 场景"""
        collections = ["landsat-c2-l2"]
        
        search_params = {
            "collections": collections,
            "limit": limit
        }
        
        if bbox:
            search_params["bbox"] = bbox
        
        if start_date and end_date:
            search_params["datetime"] = f"{start_date}T00:00:00Z/{end_date}T23:59:59Z"
        elif start_date:
            search_params["datetime"] = f"{start_date}T00:00:00Z/.."
        elif end_date:
            search_params["datetime"] = f"./{end_date}T23:59:59Z"
        
        search = self.catalog.search(**search_params)
        items = list(search.items())
        
        # 过滤云量
        filtered_items = []
        for item in items:
            cloud_cover = item.properties.get('eo:cloud_cover', 0)
            if cloud_cover <= max_cloud:
                filtered_items.append(item)
        
        results = []
        for item in filtered_items:
            assets = {}
            for key, asset in item.assets.items():
                # 获取签名 URL
                signed_url = asset.href
                assets[key] = {
                    'url': signed_url,
                    'title': asset.title or key,
                    'size': None  # MPC 不直接提供大小
                }
            
            results.append({
                'id': item.id,
                'datetime': item.datetime.isoformat() if item.datetime else None,
                'cloud_cover': item.properties.get('eo:cloud_cover', 0),
                'path_row': item.properties.get('landsat:product_id', '').split('_')[3] if item.properties.get('landsat:product_id') else None,
                'assets': assets,
                'bbox': item.bbox,
                'properties': item.properties
            })
        
        return results
    
    def get_download_urls(self, scene_id: str, bands: List[str] = None) -> Dict[str, str]:
        """获取特定场景的下载 URLs"""
        # 需要重新搜索获取该场景
        search = self.catalog.search(collections=["landsat-c2-l2"], ids=[scene_id])
        items = list(search.items())
        
        if not items:
            print(f"未找到场景: {scene_id}")
            return {}
        
        item = items[0]
        urls = {}
        
        for key, asset in item.assets.items():
            if bands is None or key in bands:
                urls[key] = asset.href  # 已经是签名 URL
        
        return urls


class EESource:
    """Google Earth Engine 数据源 (仅用于搜索，下载需额外处理)"""
    
    def __init__(self):
        if not EE_AVAILABLE:
            raise ImportError("请安装: pip install earthengine-api")
        
        try:
            ee.Initialize()
        except Exception as e:
            print(f"GEE 初始化失败，请先运行: earthengine authenticate")
            print(f"错误: {e}")
            raise
    
    def search(
        self,
        bbox: Optional[List[float]] = None,
        start_date: str = None,
        end_date: str = None,
        max_cloud: float = 100,
        sensor: str = "LANDSAT/LC09/C02/T1_L2",
        limit: int = 10
    ) -> List[Dict]:
        """搜索 Landsat 场景"""
        collections = [
            "LANDSAT/LC09/C02/T1_L2",
            "LANDSAT/LC08/C02/T1_L2",
            "LANDSAT/LE07/C02/T1_L2",
            "LANDSAT/LT05/C02/T1_L2"
        ]
        
        all_results = []
        
        for collection in collections:
            try:
                fc = ee.ImageCollection(collection)
                
                if bbox:
                    geom = ee.Geometry.Rectangle(bbox)
                    fc = fc.filterBounds(geom)
                
                if start_date:
                    fc = fc.filterDate(start_date, end_date or datetime.now().strftime('%Y-%m-%d'))
                
                # 云量过滤
                fc = fc.filterMetadata('CLOUD_COVER', 'less_than', max_cloud)
                
                fc = fc.limit(limit - len(all_results))
                images = fc.getInfo()['features']
                
                for img in images:
                    props = img['properties']
                    all_results.append({
                        'id': img['id'],
                        'datetime': props.get('system:time_start'),
                        'cloud_cover': props.get('CLOUD_COVER', 0),
                        'path_row': props.get('WRS_PATH', '') + props.get('WRS_ROW', ''),
                        'sensor': collection,
                        'properties': props
                    })
                
                if len(all_results) >= limit:
                    break
                    
            except Exception as e:
                print(f"集合 {collection} 搜索失败: {e}")
                continue
        
        return all_results[:limit]


def save_metadata(scenes: List[Dict], filepath: Path):
    """保存元数据到 JSON 文件"""
    metadata = {
        'generated_at': datetime.now().isoformat(),
        'count': len(scenes),
        'scenes': scenes
    }
    
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(metadata, f, indent=2, ensure_ascii=False)
    
    print(f"元数据已保存: {filepath}")


def main():
    parser = argparse.ArgumentParser(
        description="Landsat 多源数据下载器 (支持 AWS, MPC, GEE)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例用法:
  # MPC 搜索并下载
  python %(prog)s --source mpc --bbox "116.0,39.5,117.0,40.5" --start-date 2023-01-01 --end-date 2023-12-31 --max-cloud 10

  # AWS 直接下载已知 Scene ID
  python %(prog)s --source aws --scene-id LC09_L2SR_123032_20230101_20230101_02_T1 --file-type tar.gz

  # GEE 搜索
  python %(prog)s --source ee --bbox "116.0,39.5,117.0,40.5" --list-only

  # 自定义并发数和输出目录
  python %(prog)s --source mpc --bbox "116.0,39.5,117.0,40.5" --max-workers 5 --output-dir ./landsat_data
        """
    )
    
    # 数据源选择
    parser.add_argument(
        '--source',
        type=str,
        choices=['aws', 'mpc', 'ee'],
        default='mpc',
        help='数据源 (默认: mpc)'
    )
    
    # 搜索参数
    parser.add_argument('--bbox', type=str, help='地理范围: "min_lon,min_lat,max_lon,max_lat"')
    parser.add_argument('--start-date', type=str, help='开始日期: YYYY-MM-DD')
    parser.add_argument('--end-date', type=str, help='结束日期: YYYY-MM-DD')
    parser.add_argument('--max-cloud', type=float, default=100, help='最大云量百分比 (默认: 100)')
    parser.add_argument('--sensor', type=str, default='OLI_TIRS', help='传感器类型')
    parser.add_argument('--limit', type=int, default=10, help='最大返回结果数 (默认: 10)')
    
    # 下载参数
    parser.add_argument('--scene-id', type=str, help='直接下载指定的 Scene ID')
    parser.add_argument('--file-type', type=str, default='tar.gz', help='文件类型 (tar.gz, json, B1-B11, QA_PIXEL 等)')
    parser.add_argument('--bands', type=str, nargs='+', help='下载特定波段 (MPC 专用)')
    
    # 输出和控制
    parser.add_argument('--output-dir', type=str, default='./downloads', help='输出目录 (默认: ./downloads)')
    parser.add_argument('--list-only', action='store_true', help='仅列出结果，不下载')
    parser.add_argument('--save-metadata', action='store_true', help='保存元数据到 JSON 文件')
    
    # 性能参数
    parser.add_argument('--max-workers', type=int, default=3, help='最大并发线程数 (默认: 3, 避免被封禁)')
    parser.add_argument('--max-retries', type=int, default=5, help='最大重试次数 (默认: 5)')
    parser.add_argument('--timeout', type=int, default=30, help='请求超时时间 (秒, 默认: 30)')
    
    args = parser.parse_args()
    
    # 解析 bbox
    bbox = None
    if args.bbox:
        try:
            bbox = [float(x) for x in args.bbox.split(',')]
            if len(bbox) != 4:
                raise ValueError
        except:
            print("错误: bbox 格式应为 'min_lon,min_lat,max_lon,max_lat'")
            sys.exit(1)
    
    # 初始化下载管理器
    downloader = DownloadManager(
        output_dir=args.output_dir,
        max_workers=args.max_workers,
        max_retries=args.max_retries,
        timeout=args.timeout
    )
    
    # 初始化数据源
    try:
        if args.source == 'aws':
            source = AWSSource(use_boto3=BOTO3_AVAILABLE)
        elif args.source == 'mpc':
            if not MPC_AVAILABLE:
                print("错误: MPC 需要安装: pip install pystac-client planetary-computer")
                sys.exit(1)
            source = MPCSource()
        elif args.source == 'ee':
            if not EE_AVAILABLE:
                print("错误: GEE 需要安装: pip install earthengine-api")
                sys.exit(1)
            source = EESource()
    except Exception as e:
        print(f"初始化数据源失败: {e}")
        sys.exit(1)
    
    scenes = []
    download_tasks = []
    
    # 场景搜索或直接下载
    if args.scene_id:
        # 直接下载指定场景
        if args.source == 'aws':
            url = source.get_download_url(args.scene_id, args.file_type)
            if url:
                size = source.get_file_size(args.scene_id, args.file_type)
                download_tasks.append({
                    'url': url,
                    'filename': f"{args.scene_id}_{args.file_type}",
                    'expected_size': size,
                    'description': 'AWS Download'
                })
        elif args.source == 'mpc':
            bands = args.bands if args.bands else None
            urls = source.get_download_urls(args.scene_id, bands)
            for band, info in urls.items():
                download_tasks.append({
                    'url': info,
                    'filename': f"{args.scene_id}_{band}.tif",
                    'description': 'MPC Download'
                })
        
        if not download_tasks:
            print(f"未能获取 {args.scene_id} 的下载链接")
            sys.exit(1)
    
    else:
        # 搜索场景
        if not (args.bbox or args.start_date):
            print("错误: 需要提供 --bbox 或 --start-date 进行搜索，或使用 --scene-id 直接下载")
            sys.exit(1)
        
        print(f"正在搜索 {args.source.upper()} 数据源...")
        scenes = source.search(
            bbox=bbox,
            start_date=args.start_date,
            end_date=args.end_date,
            max_cloud=args.max_cloud,
            sensor=args.sensor,
            limit=args.limit
        )
        
        print(f"找到 {len(scenes)} 个场景")
        
        if not scenes:
            sys.exit(0)
        
        # 打印搜索结果
        for i, scene in enumerate(scenes, 1):
            print(f"\n[{i}] {scene['id']}")
            print(f"    时间: {scene.get('datetime', 'N/A')}")
            print(f"    云量: {scene.get('cloud_cover', 'N/A')}%")
            print(f"    行列: {scene.get('path_row', 'N/A')}")
        
        if args.list_only:
            sys.exit(0)
        
        # 准备下载任务
        confirm = input(f"\n是否下载这 {len(scenes)} 个场景？(y/n): ")
        if confirm.lower() != 'y':
            print("已取消下载")
            sys.exit(0)
        
        if args.source == 'mpc':
            for scene in scenes:
                bands = args.bands if args.bands else list(scene['assets'].keys())[:5]  # 默认下载前 5 个波段
                for band in bands:
                    if band in scene['assets']:
                        download_tasks.append({
                            'url': scene['assets'][band]['url'],
                            'filename': f"{scene['id']}_{band}.tif",
                            'description': 'MPC Download'
                        })
    
    # 执行下载
    if download_tasks:
        print(f"\n开始下载 {len(download_tasks)} 个文件 (并发数: {args.max_workers})...")
        results = downloader.download_multiple(download_tasks)
        
        # 统计结果
        success_count = sum(1 for s, _ in results.values() if s)
        fail_count = len(results) - success_count
        
        print(f"\n{'='*50}")
        print(f"下载完成: {success_count} 成功, {fail_count} 失败")
        
        if fail_count > 0:
            print("\n失败的文件:")
            for filename, (success, msg) in results.items():
                if not success:
                    print(f"  - {filename}: {msg}")
    
    # 保存元数据
    if args.save_metadata and scenes:
        metadata_file = Path(args.output_dir) / f"metadata_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        save_metadata(scenes, metadata_file)


if __name__ == "__main__":
    main()
