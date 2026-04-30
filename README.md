# remote-sensing-data

用于搜索并下载 Sentinel-2 数据（Copernicus Data Space Ecosystem）。

## 功能

- 按区域、时间、云量、数据级别（L1C/L2A）搜索 Sentinel-2 产品
- 区域支持两种方式：`--bbox` 或 `--roi-file`（GeoJSON/Shapefile）
- 命令行展示搜索结果（时间、云量、类型、大小、标题）
- 展示下载进度条
- 支持断点续传（`.part` 临时文件 + HTTP Range）

## 安装依赖

```bash
python -m pip install requests tqdm
```

如果你要读取 `shp`，还需要：

```bash
python -m pip install pyshp
```

## 使用示例

### 1) 使用 bbox

```bash
python sentinel2_downloader.py \
  --username your_cdse_username \
  --password your_cdse_password \
  --bbox "116.1,39.7,116.8,40.2" \
  --start-date 2024-01-01 \
  --end-date 2024-01-31 \
  --max-cloud 20 \
  --level L2A \
  --max-records 10 \
  --download-index 0 \
  --output-dir downloads
```

### 2) 使用 GeoJSON / SHP 文件

```bash
python sentinel2_downloader.py \
  --username your_cdse_username \
  --password your_cdse_password \
  --roi-file ./roi.geojson \
  --start-date 2024-01-01 \
  --end-date 2024-01-31 \
  --max-cloud 20 \
  --level L2A
```

### 仅搜索不下载

```bash
python sentinel2_downloader.py \
  --username your_cdse_username \
  --password your_cdse_password \
  --bbox "116.1,39.7,116.8,40.2" \
  --start-date 2024-01-01 \
  --end-date 2024-01-31 \
  --list-only
```

## 参数说明

- `--bbox`: `min_lon,min_lat,max_lon,max_lat`（WGS84）
- `--roi-file`: 区域文件（`.geojson` / `.json` / `.shp`）
- `--start-date` / `--end-date`: 日期格式 `YYYY-MM-DD`
- `--max-cloud`: 最大云量百分比
- `--level`: `L1C` 或 `L2A`
- `--download-index`: 下载哪条搜索结果（从 0 开始）

## 说明

- `--bbox` 与 `--roi-file` 二选一。
- 需要 CDSE 账户（用户名/密码）用于获取访问令牌。
- 如果下载中断，再次执行同一命令会自动续传。
- Shapefile 当前读取第一个 Polygon 几何作为检索范围。
