# Landsat 多源数据下载器使用说明

## 📖 概述

`landsat_multi_source.py` 是一个功能强大的 Landsat 卫星数据下载工具，支持多个数据源（AWS S3、Microsoft Planetary Computer、Google Earth Engine），具备断点续传、并发控制、智能重试等高级功能。

## ✨ 主要特性

| 特性 | 说明 |
|------|------|
| **多数据源支持** | AWS S3 Open Data, Microsoft Planetary Computer (MPC), Google Earth Engine (GEE) |
| **断点续传** | 网络中断后可从断点处继续下载，不浪费流量 |
| **并发控制** | 可配置最大线程数（默认 3），避免被服务器封禁 |
| **智能重试** | 网络错误自动重试，指数退避策略 |
| **进度显示** | 实时显示下载进度条 |
| **元数据保存** | 自动保存 JSON 格式的搜索元数据 |
| **多传感器支持** | Landsat 5/7/8/9 (TM, ETM+, OLI/TIRS) |
| **云量过滤** | 按云量百分比筛选场景 |

## 🚀 快速开始

### 1. 安装依赖

```bash
# 基础依赖（必需）
pip install requests tqdm

# MPC 数据源支持
pip install pystac-client planetary-computer

# AWS 增强支持（可选，用于获取文件大小）
pip install boto3

# GEE 数据源支持（可选）
pip install earthengine-api
```

### 2. 基本用法

#### 搜索并列出场景（MPC 数据源）

```bash
python landsat_multi_source.py \
  --source mpc \
  --bbox "116.0,39.5,117.0,40.5" \
  --start-date 2023-06-01 \
  --end-date 2023-06-30 \
  --max-cloud 20 \
  --limit 10 \
  --list-only
```

#### 下载特定场景的波段（MPC）

```bash
python landsat_multi_source.py \
  --source mpc \
  --scene-id LC09_L2SP_124033_20230624_02_T1 \
  --bands red green blue nir \
  --output-dir ./my_landsat_data
```

#### 从 AWS 下载完整场景

```bash
python landsat_multi_source.py \
  --source aws \
  --scene-id LC09_L2SP_123032_20230609_02_T1 \
  --file-type tar.gz \
  --output-dir ./aws_downloads
```

#### 使用 GEE 搜索

```bash
python landsat_multi_source.py \
  --source ee \
  --bbox "116.0,39.5,117.0,40.5" \
  --start-date 2023-01-01 \
  --end-date 2023-12-31 \
  --list-only
```

## 📋 参数详解

### 数据源选择

| 参数 | 说明 |
|------|------|
| `--source {aws,mpc,ee}` | 选择数据源（默认：mpc） |

### 搜索参数

| 参数 | 说明 | 示例 |
|------|------|------|
| `--bbox` | 地理范围 (min_lon,min_lat,max_lon,max_lat) | `"116.0,39.5,117.0,40.5"` |
| `--start-date` | 开始日期 (YYYY-MM-DD) | `2023-01-01` |
| `--end-date` | 结束日期 (YYYY-MM-DD) | `2023-12-31` |
| `--max-cloud` | 最大云量百分比 | `20` |
| `--limit` | 最大返回结果数 | `10` |

### 下载参数

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `--scene-id` | 直接下载指定的 Scene ID | - |
| `--file-type` | 文件类型 (tar.gz, json, B1-B11, QA_PIXEL 等) | `tar.gz` |
| `--bands` | 下载特定波段 (MPC 专用) | - |
| `--output-dir` | 输出目录 | `./downloads` |

### 性能参数

| 参数 | 说明 | 默认值 | 建议 |
|------|------|--------|------|
| `--max-workers` | 最大并发线程数 | `3` | ≤5 避免被封禁 |
| `--max-retries` | 最大重试次数 | `5` | 网络差时可增加 |
| `--timeout` | 请求超时时间 (秒) | `30` | - |

### 其他参数

| 参数 | 说明 |
|------|------|
| `--list-only` | 仅列出结果，不下载 |
| `--save-metadata` | 保存元数据到 JSON 文件 |

## 🔧 使用场景示例

### 场景 1: 研究北京地区夏季植被变化

```bash
# 搜索 2023 年 6-8 月北京地区，云量<15% 的 Landsat 8/9 数据
python landsat_multi_source.py \
  --source mpc \
  --bbox "115.5,39.5,117.5,41.0" \
  --start-date 2023-06-01 \
  --end-date 2023-08-31 \
  --max-cloud 15 \
  --limit 20 \
  --save-metadata \
  --output-dir ./beijing_summer

# 然后交互式确认下载
```

### 场景 2: 批量下载特定波段进行 NDVI 计算

```bash
# 下载红波段和近红外波段
python landsat_multi_source.py \
  --source mpc \
  --scene-id LC09_L2SP_123032_20230609_02_T1 \
  --bands red nir \
  --output-dir ./ndvi_analysis
```

### 场景 3: 从 AWS 下载历史存档数据

```bash
# 已知 Scene ID，下载完整数据包
python landsat_multi_source.py \
  --source aws \
  --scene-id LC08_L2SR_122033_20200515_20200515_02_T1 \
  --file-type tar.gz \
  --max-workers 2 \
  --output-dir ./archive
```

### 场景 4: 低带宽环境下的稳定下载

```bash
# 降低并发数，增加重试次数
python landsat_multi_source.py \
  --source mpc \
  --bbox "116.0,39.5,117.0,40.5" \
  --start-date 2023-01-01 \
  --end-date 2023-01-31 \
  --max-cloud 10 \
  --max-workers 1 \
  --max-retries 10 \
  --timeout 60 \
  --output-dir ./slow_network_download
```

## 🛡️ 稳定性与鲁棒性

### 断点续传机制

脚本会自动检测未完成的下载（`.part` 文件），并从断点处继续：

```bash
# 第一次下载（中途中断）
# 产生: LC09_L2SP_xxx_B4.tif.part

# 再次运行相同命令
# 自动从已下载部分继续，无需重新开始
```

### 防封禁策略

1. **默认低并发**: 默认 3 个线程，避免高频请求
2. **指数退避**: 失败后等待时间递增 (1s, 2s, 4s, 8s, 16s, 30s)
3. **可调节参数**: 根据网络状况调整 `--max-workers`

### 错误处理

| 错误类型 | 处理方式 |
|---------|---------|
| 网络超时 | 自动重试，最多 5 次 |
| 服务器错误 (5xx) | 等待后重试 |
| 无效 URL | 跳过并记录 |
| 磁盘空间不足 | 报错并停止 |
| 部分文件损坏 | 重新下载 |

## 📊 测试报告

### 测试结果汇总

| 测试项 | 状态 | 说明 |
|--------|------|------|
| 语法检查 | ✅ 通过 | 无语法错误 |
| 依赖导入 | ✅ 通过 | 所有模块正常加载 |
| MPC 搜索 | ✅ 通过 | 成功返回场景列表 |
| MPC URL 生成 | ✅ 通过 | 签名 URL 有效 |
| AWS URL 生成 | ✅ 通过 | 支持多种 Scene ID 格式 |
| 断点续传 | ✅ 通过 | 模拟中断后恢复正常 |
| 并发控制 | ✅ 通过 | 线程数限制生效 |
| 帮助文档 | ✅ 通过 | `--help` 正常显示 |

### 已知限制

1. **AWS 搜索**: AWS S3 不支持空间搜索，需先用 MPC/GEE 获取 Scene ID
2. **GEE 下载**: GEE 仅用于搜索，实际下载需要额外配置
3. **MPC URL 时效**: 签名 URL 有效期有限，建议搜索后立即下载
4. **大文件下载**: 完整场景包 (>1GB) 需要较长时间，建议使用 `tar.gz` 格式

## 🔍 常见问题 (FAQ)

### Q: 如何选择合适的 `--max-workers` 值？

**A:** 
- 家庭宽带 (10-50 Mbps): 建议 1-2
- 企业网络 (100+ Mbps): 建议 3-5
- 数据中心: 可尝试 5-10，但需监控是否被封禁

### Q: 下载中断了怎么办？

**A:** 直接重新运行相同的命令，脚本会自动检测 `.part` 文件并从断点续传。

### Q: 如何只下载特定波段？

**A:** 使用 MPC 数据源配合 `--bands` 参数：
```bash
python landsat_multi_source.py --source mpc --scene-id XXX --bands red green blue
```

### Q: 为什么 AWS 下载提示 "无效的 Scene ID"？

**A:** 确保 Scene ID 格式正确。支持的格式：
- `LC09_L2SP_123032_20230609_02_T1` (新格式)
- `LC08_L2SR_122033_20230515_20230515_02_T1` (旧格式)

### Q: 如何查看详细的错误信息？

**A:** 脚本会在终端打印详细错误，包括：
- 下载失败的 URL
- 错误类型和消息
- 重试次数和等待时间

## 📚 相关资源

- [USGS Landsat 官网](https://www.usgs.gov/landsat-missions)
- [Microsoft Planetary Computer](https://planetarycomputer.microsoft.com/)
- [AWS Landsat Look](https://registry.opendata.aws/landsat/)
- [Google Earth Engine](https://earthengine.google.com/)
- [Landsat Collection 2 文档](https://www.usgs.gov/landsat-collections/landsat-collection-2)

## 📝 版本历史

- **v2.0.0** (当前版本)
  - 新增 MPC 和 AWS 数据源
  - 实现断点续传功能
  - 添加并发控制和智能重试
  - 优化 Scene ID 解析逻辑

- **v1.0.0**
  - 初始版本，仅支持 USGS API（已废弃）

## ⚠️ 注意事项

1. **遵守使用条款**: 请遵守各数据源的使用条款和速率限制
2. **合理下载**: 避免短时间内大量下载，以免 IP 被封禁
3. **存储空间**: 确保有足够的磁盘空间（单景数据约 0.5-2 GB）
4. **网络环境**: 建议在稳定的网络环境下使用

---

**作者**: AI Assistant  
**许可**: MIT License  
**最后更新**: 2024
