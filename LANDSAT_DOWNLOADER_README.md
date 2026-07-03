# Landsat 数据下载器使用说明

## 概述

`landsat_downloader.py` 是一个用于搜索和下载 Landsat 卫星数据的 Python 脚本，支持 USGS M2M API，具备进度显示和断点续传功能。

## 功能特性

- **多传感器支持**: OLI_TIRS (Landsat 8/9)、TM、ETM、MSS
- **多数据级别**: L1TP (标准地形校正)、L2SP (地表反射率)、L1GT (系统校正)
- **灵活搜索**: 按时间范围、云量阈值、地理区域筛选
- **区域输入**: 支持 bbox 坐标或 GeoJSON/Shapefile 文件
- **下载优化**: 带进度条显示、支持断点续传
- **错误处理**: 完善的异常捕获和用户友好的错误提示

## 环境要求

### Python 版本
- Python 3.9+

### 依赖安装
```bash
pip install requests tqdm
```

可选依赖（如需使用 Shapefile）：
```bash
pip install pyshp
```

## 前置准备

### 1. 注册 USGS EarthExplorer 账号
访问 https://earthexplorer.usgs.gov/ 注册免费账号

### 2. 确认账号权限
确保账号已同意 Landsat 数据使用条款

## 使用方法

### 基本语法
```bash
python landsat_downloader.py --username <用户名> --password <密码> [区域参数] [其他选项]
```

### 必需参数

| 参数 | 说明 |
|------|------|
| `--username` | USGS EarthExplorer 用户名 |
| `--password` | USGS EarthExplorer 密码 |
| `--start-date` | 开始日期 (YYYY-MM-DD) |
| `--end-date` | 结束日期 (YYYY-MM-DD) |
| `--bbox` 或 `--roi-file` | 二选一：边界框坐标 或 区域文件 |

### 区域参数（二选一）

#### 方式一：BBOX 坐标
```bash
--bbox "min_lon,min_lat,max_lon,max_lat"
```
示例（北京区域）：
```bash
--bbox "116.0,39.5,117.0,40.5"
```

#### 方式二：区域文件
```bash
--roi-file path/to/area.geojson
```
支持格式：`.geojson`, `.json`, `.shp`

GeoJSON 示例：
```json
{
  "type": "Polygon",
  "coordinates": [[
    [116.0, 39.5],
    [117.0, 39.5],
    [117.0, 40.5],
    [116.0, 40.5],
    [116.0, 39.5]
  ]]
}
```

### 可选参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--max-cloud` | 20 | 最大云量百分比 (0-100) |
| `--sensor` | OLI_TIRS | 传感器类型：OLI_TIRS/TM/ETM/MSS |
| `--level` | L1TP | 数据级别：L1TP/L2SP/L1GT |
| `--max-records` | 20 | 最多返回记录数 |
| `--output-dir` | downloads | 下载目录 |
| `--download-index` | 0 | 下载第几个结果（从 0 开始） |
| `--timeout` | 60 | 网络请求超时秒数 |
| `--list-only` | False | 仅列出结果不下载 |

## 使用示例

### 示例 1：下载 Landsat 8/9 数据（北京区域）
```bash
python landsat_downloader.py \
  --username YOUR_USERNAME \
  --password YOUR_PASSWORD \
  --bbox "116.0,39.5,117.0,40.5" \
  --start-date 2023-06-01 \
  --end-date 2023-08-31 \
  --max-cloud 10 \
  --sensor OLI_TIRS \
  --level L1TP
```

### 示例 2：下载 Landsat 5 TM 历史数据
```bash
python landsat_downloader.py \
  --username YOUR_USERNAME \
  --password YOUR_PASSWORD \
  --bbox "120.0,30.0,121.0,31.0" \
  --start-date 2010-01-01 \
  --end-date 2010-12-31 \
  --max-cloud 5 \
  --sensor TM \
  --level L1TP \
  --max-records 50
```

### 示例 3：使用 GeoJSON 文件定义区域
```bash
python landsat_downloader.py \
  --username YOUR_USERNAME \
  --password YOUR_PASSWORD \
  --roi-file study_area.geojson \
  --start-date 2022-01-01 \
  --end-date 2022-12-31 \
  --max-cloud 15
```

### 示例 4：仅搜索预览，不下载
```bash
python landsat_downloader.py \
  --username YOUR_USERNAME \
  --password YOUR_PASSWORD \
  --bbox "116.0,39.5,117.0,40.5" \
  --start-date 2023-01-01 \
  --end-date 2023-12-31 \
  --list-only
```

### 示例 5：下载搜索结果中的第 2 个产品
```bash
python landsat_downloader.py \
  --username YOUR_USERNAME \
  --password YOUR_PASSWORD \
  --bbox "116.0,39.5,117.0,40.5" \
  --start-date 2023-01-01 \
  --end-date 2023-12-31 \
  --download-index 1 \
  --output-dir my_landsat_data
```

### 示例 6：下载地表反射率产品（L2SP）
```bash
python landsat_downloader.py \
  --username YOUR_USERNAME \
  --password YOUR_PASSWORD \
  --bbox "116.0,39.5,117.0,40.5" \
  --start-date 2023-01-01 \
  --end-date 2023-12-31 \
  --sensor OLI_TIRS \
  --level L2SP \
  --max-cloud 5
```

## 输出说明

### 搜索结果显示
```
找到 5 条记录:

Idx  Acquisition Date     Cloud%   Size         Display ID
------------------------------------------------------------
0    2023-08-15           2.34     850 MB       LC09_L1TP_123034_20230815...
1    2023-07-20           5.12     845 MB       LC09_L1TP_123034_20230720...
...
```

### 下载进度
```
[Auth] 正在登录 USGS EarthExplorer...

[1/3] 正在搜索产品...
数据集：landsat_ot_c2_l1
时间范围：2023-01-01 至 2023-12-31
最大云量：10%

[3/3] 获取下载链接...
下载链接已获取

[4/4] 开始下载（支持断点续传）...
LC09_L1TP_123034_20230815...tar.gz: 100%|████████| 850MB/850MB [02:15<00:00, 6.3MB/s]
下载完成：downloads/LC09_L1TP_123034_20230815...tar.gz
```

## 断点续传

如果下载中断：
1. 部分下载的文件会以 `.part` 后缀保存
2. 重新运行相同命令会自动从断点继续下载
3. 已完成下载的文件会被跳过

## 常见问题

### Q1: 登录失败
**原因**: 用户名/密码错误 或 账号未激活  
**解决**: 
- 检查用户名密码是否正确
- 登录 EarthExplorer 网页确认账号状态
- 确认已同意数据使用条款

### Q2: 搜索结果为空
**可能原因**:
- 时间范围内无数据
- 云量阈值过低
- 区域无覆盖
- 传感器在该时段未工作

**建议**:
- 扩大时间范围
- 提高 `--max-cloud` 值
- 更换传感器类型（如尝试 TM 历史数据）

### Q3: 下载链接获取失败
**原因**: 
- 数据暂不可用
- API 限流

**解决**:
- 稍后重试
- 增加 `--timeout` 值
- 减少并发请求

### Q4: 下载速度慢
**建议**:
- 选择非高峰时段
- 检查网络连接
- 考虑使用 USGS 提供的其他下载方式

### Q5: Shapefile 读取错误
**解决**:
```bash
pip install pyshp
```
确保 Shapefile 包含完整的 `.shp`, `.shx`, `.dbf` 文件

## 错误代码

| 退出码 | 含义 |
|--------|------|
| 0 | 成功 |
| 1 | 一般错误 |
| 2 | download-index 超出范围 |
| 130 | 用户中断 (Ctrl+C) |

## 注意事项

1. **API 限制**: USGS M2M API 有请求频率限制，避免短时间内大量请求
2. **数据安全**: 不要在脚本中硬编码密码，建议使用环境变量
3. **存储空间**: Landsat 场景文件通常为 800MB-1GB，确保足够磁盘空间
4. **网络稳定**: 大文件下载需要稳定网络连接
5. **数据政策**: 遵守 USGS 数据使用条款和引用要求

## 相关资源

- [USGS EarthExplorer](https://earthexplorer.usgs.gov/)
- [Landsat 手册](https://www.usgs.gov/landsat-missions)
- [M2M API 文档](https://www.usgs.gov/media/files/machine-machine-api-documentation)
- [Landsat 数据格式说明](https://www.usgs.gov/landsat-missions/landsat-collection-2-level-1-data-format)

## 技术支持

如遇问题，请检查：
1. 脚本版本是否最新
2. Python 和依赖包版本是否符合要求
3. USGS 服务状态是否正常
4. 查看错误信息和日志输出

---

*最后更新：2024*
