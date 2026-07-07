# BinlogViz - MySQL Binlog 可视化解析工具

<p align="center">
  <strong>⚡ 将 my2sql 的强大功能完全可视化 — 支持 MySQL 5.7/8.0 全版本</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/MySQL-5.7%20%7C%208.0-blue" alt="MySQL">
  <img src="https://img.shields.io/badge/Python-3.12+-green" alt="Python">
  <img src="https://img.shields.io/badge/Vue-3.4+-brightgreen" alt="Vue">
  <img src="https://img.shields.io/badge/License-MIT-yellow" alt="License">
  <img src="https://img.shields.io/badge/Docker-Ready-blue" alt="Docker">
</p>

---

## 📖 项目简介

BinlogViz 是一款 **MySQL Binlog 可视化解析工具**，将命令行工具 [my2sql](https://github.com/liuhr/my2sql) 的全部功能通过 Web 界面可视化操作，并融合了 [mysql-binlog-analyzer](https://github.com/jichenghan800/mysql-binlog-analyzer) 的可视化设计理念。

**核心价值：**
- 🖥️ **全功能可视化** — my2sql 的所有参数和选项都通过 Web 界面操作，无需记忆命令行参数
- ⚡ **原生 Binlog 解析** — 直接解析二进制 binlog 文件，不依赖 mysqlbinlog 外部工具
- 🔄 **原始 SQL + 回滚 SQL** — 一键生成原始 SQL 和回滚 SQL（闪回）
- 📊 **DML 统计 + 事务分析** — 可视化大事务、长事务检测
- 🌟 **MySQL 8.0 全特性支持** — JSON 部分更新、隐形列、降序索引等
- 🐳 **一键 Docker 部署** — docker-compose up 即可使用

---

## ✨ 功能特性

### 解析模式
| 模式 | 说明 | 对应 my2sql 参数 |
|------|------|-----------------|
| **文件模式 (file)** | 离线解析本地 binlog 文件 | `-mode file` |
| **复制模式 (repl)** | 连接 MySQL 伪装从库拉取 binlog | `-mode repl` |

### 工作类型
| 类型 | 说明 | 对应 my2sql 参数 |
|------|------|-----------------|
| **原始 SQL (2sql)** | 生成 INSERT/UPDATE/DELETE 原始语句 | `-work-type 2sql` |
| **回滚 SQL (rollback)** | 生成反向操作语句，用于数据闪回 | `-work-type rollback` |
| **DML 统计 (stats)** | 统计各表 DML 数量、大事务/长事务分析 | `-work-type stats` |

### SQL 生成选项
- ✅ 添加额外信息注释（数据库/表/时间/位置）
- ✅ 去除库名前缀
- ✅ 全列信息（UPDATE 包含未变更列）
- ✅ INSERT 去除主键
- ✅ 使用唯一键作为 WHERE 条件
- ✅ 按表分文件导出
- ✅ 指定时区解析时间字段

### 过滤条件
- 📂 按数据库过滤（逗号分隔）
- 📋 按表过滤（逗号分隔）
- 🔖 按 SQL 类型过滤（INSERT/UPDATE/DELETE）
- ⏰ 按时间范围过滤
- 📍 按位置范围过滤（start-pos / stop-pos）

### 事务分析
- 📊 各表 DML 操作数量统计
- ⚠️ 大事务检测（可配置行数阈值）
- ⏳ 长事务检测（可配置时间阈值）
- 🔍 事务 SQL 样本查看

### MySQL 8.0 专项支持
| 特性 | 说明 |
|------|------|
| **JSON 部分更新** | 检测 `binlog_row_value_options=PARTIAL_JSON` 导致的 JSON 部分更新 |
| **隐形列 (Invisible Columns)** | 识别和处理 INVISIBLE 列 |
| **降序索引** | 检测 DESC 索引对 binlog 行顺序的影响 |
| **事务压缩** | 支持 `binlog_transaction_compression` |
| **增强 GTID** | 利用 MySQL 8.0 的 GTID 改进进行事务追踪 |
| **CTE / 窗口函数** | 透明处理，正确解析底层行操作 |
| **CHECK 约束** | 仅记录通过约束的操作 |
| **函数索引** | 正确处理表达式索引 |
| **SET PERSIST** | 识别持久化配置变更 |

### 可视化功能
- 📈 DML 操作分布饼图
- 📊 表 DML 统计柱状图（TOP 15）
- 🎨 SQL 字段差异高亮对比
- 📋 分页结果展示
- 💾 SQL 导出（原始/回滚，可按表分组）
- 🔍 全文搜索过滤
- 📱 响应式设计，支持移动端

---

## 🏗️ 技术架构

```
┌─────────────────────────────────────────────────────┐
│                    Web Browser                       │
│  Vue 3 + Element Plus + ECharts                      │
│  ┌──────────┬──────────┬──────────┬──────────┐      │
│  │ 仪表盘   │ 解析配置 │ 结果查看 │ 统计分析 │      │
│  └──────────┴──────────┴──────────┴──────────┘      │
└────────────────────┬────────────────────────────────┘
                     │ HTTP / REST API
┌────────────────────┴────────────────────────────────┐
│              FastAPI Backend (Python)                │
│  ┌──────────┬──────────┬──────────┬──────────┐      │
│  │ 连接管理 │ 解析引擎 │ SQL生成  │ 统计分析 │      │
│  └──────────┴──────────┴──────────┴──────────┘      │
│  ┌──────────────────────────────────────┐            │
│  │  mysql-replication (原生Binlog解析)   │            │
│  └──────────────────────────────────────┘            │
│  ┌──────────────────────────────────────┐            │
│  │  MySQL 8.0 特性检测引擎               │            │
│  └──────────────────────────────────────┘            │
└────────────────────┬────────────────────────────────┘
                     │
          ┌──────────┴──────────┐
          │  文件模式           │  复制模式
          │  (离线Binlog)       │  (MySQL连接)
          └─────────────────────┘
```

### 技术栈
| 层级 | 技术 | 说明 |
|------|------|------|
| 前端 | Vue 3.4 + Element Plus 2.7 | 响应式 SPA 界面 |
| 图表 | ECharts 5.5 | 数据可视化 |
| 后端 | Python 3.12 + FastAPI | 高性能异步 API |
| Binlog 解析 | mysql-replication 1.0+ | 原生 Python binlog 解析库 |
| 数据库驱动 | PyMySQL | MySQL 连接 |
| 部署 | Docker + docker-compose | 一键容器化部署 |

---

## 🚀 快速开始

### 方式一：Docker 一键部署（推荐）

```bash
# 克隆仓库
git clone https://github.com/acdante-zhang/binlogviz.git
cd binlogviz

# 启动服务
docker-compose up -d

# 访问
open http://localhost:8000
```

### 方式二：本地运行

```bash
# 克隆仓库
git clone https://github.com/acdante-zhang/binlogviz.git
cd binlogviz

# 创建 Python 虚拟环境
python3 -m venv venv
source venv/bin/activate  # Linux/Mac
# venv\Scripts\activate   # Windows

# 安装依赖
pip install -r backend/requirements.txt

# 启动服务
cd backend
python main.py

# 或使用 uvicorn
uvicorn main:app --host 0.0.0.0 --port 8000 --reload

# 访问
open http://localhost:8000
```

### 方式三：演示模式

无需 MySQL 连接，点击首页「演示模式」按钮即可体验完整 UI 功能。

---

## 📖 使用指南

### 1. 配置 MySQL 连接

在「连接」页面填写 MySQL 连接信息，点击「测试连接」：
- 自动检测 MySQL 版本（5.7 / 8.0）
- 检查 binlog 是否开启
- 显示 binlog 格式和 row_image 配置
- 列出可用的 binlog 文件

### 2. 配置解析参数

在「解析」页面设置解析选项：
- **选择模式**：文件模式（离线）或复制模式（在线）
- **选择工作类型**：原始 SQL / 回滚 SQL / DML 统计
- **设置过滤条件**：数据库、表、SQL 类型、时间范围、位置范围
- **SQL 生成选项**：全列信息、去主键、添加注释等
- **MySQL 8.0 选项**：JSON 部分更新检测、隐形列追踪

### 3. 查看解析结果

在「结果」页面：
- 分页浏览所有解析出的 SQL 语句
- 按数据库、表、SQL 类型过滤
- 全文搜索 SQL 内容
- 点击查看事件详情（行数据、字段差异）
- 一键导出原始 SQL 或回滚 SQL

### 4. 统计分析

在「统计」页面：
- 查看 INSERT/UPDATE/DELETE 分布饼图
- 查看各表 DML 统计柱状图
- 查看大事务和长事务详情
- 查看事务 SQL 样本

---

## 🔌 API 文档

启动服务后访问 Swagger UI：`http://localhost:8000/api/docs`

### 主要 API 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/info` | 应用信息 |
| POST | `/api/connection/test` | 测试 MySQL 连接 |
| POST | `/api/parse` | 启动 binlog 解析 |
| GET | `/api/parse/{task_id}/status` | 获取解析进度 |
| GET | `/api/parse/{task_id}/results` | 获取解析结果（分页） |
| GET | `/api/parse/{task_id}/stats` | 获取统计数据 |
| GET | `/api/parse/{task_id}/export` | 导出 SQL |
| POST | `/api/parse/{task_id}/stop` | 停止解析 |
| DELETE | `/api/parse/{task_id}` | 删除任务 |
| GET | `/api/tasks` | 列出所有任务 |
| POST | `/api/upload` | 上传 binlog 文件 |
| GET | `/api/mysql8/features` | MySQL 8.0 特性信息 |
| POST | `/api/demo` | 创建演示数据 |
| GET | `/api/databases` | 获取数据库列表 |
| GET | `/api/tables` | 获取表列表 |

---

## ⚡ 与 my2sql 功能对照

| my2sql 参数 | BinlogViz 可视化对应 | 说明 |
|-------------|---------------------|------|
| `-mode repl/file` | 解析模式单选 | 在线复制 / 离线文件 |
| `-work-type 2sql/rollback/stats` | 工作类型单选 | 原始SQL / 回滚SQL / 统计 |
| `-local-binlog-file` | 文件上传/路径输入 | 支持 drag & drop |
| `-start-file/-stop-file` | 起始/结束文件 | 日期选择器 |
| `-start-pos/-stop-pos` | 起始/结束位置 | 数字输入 |
| `-start-datetime/-stop-datetime` | 时间范围 | DateTime Picker |
| `-databases/-tables` | 数据库/表过滤 | 文本输入 |
| `-sql` | SQL类型复选 | INSERT/UPDATE/DELETE |
| `-add-extraInfo` | 添加额外信息开关 | Switch |
| `-doNotAddPrifixDb` | 不带库名前缀开关 | Switch |
| `-full-columns` | 全列信息开关 | Switch |
| `-ignorePrimaryKeyForInsert` | INSERT去主键开关 | Switch |
| `-U` | 使用唯一键开关 | Switch |
| `-file-per-table` | 按表分文件开关 | Switch |
| `-output-dir` | 自动管理 | 服务端输出目录 |
| `-output-toScreen` | Web界面直接展示 | 表格+详情 |
| `-threads` | 线程数 | 数字输入 |
| `-big-trx-row-limit` | 大事务阈值 | 数字输入 |
| `-long-trx-seconds` | 长事务阈值 | 数字输入 |
| `-tl` | 时区选择 | 下拉选择 |

---

## 🔧 MySQL 配置要求

### 最低要求
```ini
[mysqld]
log_bin = mysql-bin
binlog_format = ROW
binlog_row_image = FULL
```

### MySQL 8.0 推荐配置
```ini
[mysqld]
log_bin = mysql-bin
binlog_format = ROW
binlog_row_image = FULL
binlog_row_value_options = PARTIAL_JSON    # JSON 部分更新
gtid_mode = ON
enforce_gtid_consistency = ON
server_id = 1
# 注意：my2sql 需要 mysql_native_password 认证
default_authentication_plugin = mysql_native_password
```

### 所需权限
```sql
GRANT SELECT, REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO 'binlog_user'@'%';
```

---

## 📁 项目结构

```
binlogviz/
├── backend/
│   ├── main.py                     # FastAPI 应用入口
│   ├── requirements.txt            # Python 依赖
│   ├── app/
│   │   ├── api/
│   │   │   └── routes.py           # REST API 路由
│   │   ├── core/
│   │   │   ├── binlog_parser.py    # 核心 Binlog 解析器
│   │   │   ├── sql_builder.py      # SQL 生成器（原始+回滚）
│   │   │   ├── stats_analyzer.py   # DML 统计 & 事务分析
│   │   │   ├── mysql8_features.py  # MySQL 8.0 特性检测
│   │   │   └── config.py           # 应用配置
│   │   └── models/
│   │       └── schemas.py          # Pydantic 数据模型
│   └── Dockerfile
├── frontend/
│   ├── index.html                  # 主页面 (Vue 3 SPA)
│   └── static/
│       ├── css/
│       │   └── app.css             # 自定义样式
│       └── js/
│           └── app.js              # Vue 3 应用逻辑
├── docker-compose.yml              # Docker Compose 配置
├── Dockerfile                      # Docker 镜像构建
├── .gitignore
└── README.md
```

---

## 🌟 MySQL 8.0 特性详解

### JSON 部分更新 (Partial JSON Updates)
MySQL 8.0.3+ 引入了 `binlog_row_value_options=PARTIAL_JSON`，当更新 JSON 列时，只记录变更的部分而非整个 JSON 文档。BinlogViz 能检测到这种部分更新，并在解析结果中标注修改的 JSON 路径。

### 隐形列 (Invisible Columns)
MySQL 8.0 支持创建对 `SELECT *` 不可见的列。这些列仍然会出现在 binlog 的 ROW 事件中。BinlogViz 能识别隐形列并在解析结果中标注。

### 降序索引 (Descending Indexes)
MySQL 8.0 支持 `DESC` 关键字创建降序索引。这会影响索引扫描时行在 binlog 中的顺序。BinlogViz 能检测到降序索引的存在。

### 事务压缩 (Binary Log Transaction Compression)
MySQL 8.0.20+ 支持将多个事件打包压缩为 `TRANSACTION_PAYLOAD_EVENT`。BinlogViz 能处理压缩的事务载荷。

### CTE 和窗口函数
MySQL 8.0 的 CTE (`WITH` 子句) 和窗口函数 (`OVER` 子句) 在执行前会被解析为具体的行操作。BinlogViz 正确解析这些底层行操作，确保 SQL 重构的准确性。

---

## 📄 License

MIT License - 详见 [LICENSE](LICENSE) 文件

---

## 🙏 致谢

- [my2sql](https://github.com/liuhr/my2sql) - 强大的 Go 版 MySQL binlog 解析工具
- [mysql-binlog-analyzer](https://github.com/jichenghan800/mysql-binlog-analyzer) - 优秀的 binlog 可视化工具
- [mysql-replication](https://github.com/julien-duponchelle/python-mysql-replication) - Python MySQL binlog 解析库
- [Element Plus](https://element-plus.org/) - Vue 3 UI 组件库
- [ECharts](https://echarts.apache.org/) - 数据可视化图表库

---

## ⚠️ 注意事项

1. **回滚功能要求**：binlog 格式必须为 `ROW`，且 `binlog_row_image=FULL`
2. **仅支持 DML 回滚**：不支持 DDL 操作回滚
3. **表结构一致性**：回滚时，解析的 binlog 段内表结构需保持一致
4. **MySQL 8.0 认证**：如使用复制模式，需确保用户密码认证为 `mysql_native_password`
5. **权限要求**：连接用户需要 `SELECT, REPLICATION SLAVE, REPLICATION CLIENT` 权限
