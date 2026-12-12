# 农田托管调度台

农技员编排托管田块、分配农机与作业时序，各方签收农事后按统一作业计划执行。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 田块登记 | `field` | 田块 | 田块编号、面积亩、土壤类型 |
| 农时编排 | `season` | 农时 | 农时名称、起止日期、作物类型 |
| 农机调度 | `machine` | 农机 | 农机编号、农机类型、驾驶员 |
| 作业通知 | `task` | 作业单 | 作业日期、作业类型、田块编号 |
| 耕耘回执 | `tillagereceipt` | 回执 | 派工单号、田块、实测深度、旋耕次数、执行车辆 |
| 耕耘交割 | `tillagesettle` | 交割记录 | 结清方式、覆盖田块、待办说明、结清时点 |
| 耕耘记录 | `tillage` | 耕耘记录 | 作业日期、耕地深度、旋耕次数 |
| 播种记录 | `seed` | 播种记录 | 播种日期、种子品种、播种量斤 |
| 灌溉安排 | `irrigate` | 灌溉安排 | 灌溉日期、灌溉方式、水量方 |
| 施肥记录 | `fertilize` | 施肥记录 | 施肥日期、肥料种类、用量公斤 |
| 植保记录 | `pesticide` | 植保记录 | 施药日期、药剂名称、用量毫升 |
| 收获安排 | `harvest` | 收获安排 | 收获日期、预计产量、收割方式 |
| 烘干批次 | `drying` | 烘干批次 | 批次编号、进粮日期、水分率 |
| 仓储记录 | `storage` | 仓储记录 | 入库日期、仓号柜号、入库重量 |
| 品质检测 | `quality` | 品质检测 | 检测日期、样本编号、检测项目 |
| 变更签收 | `change` | 变更单 | 变更事项、影响田块、生效日期 |
| 田管进度 | `progress` | 田管进度 | 田块编号、当前阶段、完成率 |
| 农事笔记 | `note` | 农事笔记 | 记录日期、田块编号、观察内容 |
| 农技交接 | `handover` | 交接单 | 交出人员、接班农技、遗留事项 |
| 季末计划 | `seasonplan` | 季末计划 | 季度名称、耕种方案、植保方案 |
| 产量记录 | `cropyield` | 产量记录 | 田块编号、实收产量、亩产公斤 |
| 测土配方 | `soil` | 测土配方 | 采样日期、氮含量、磷含量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 耕耘回执与派工结清

作业通知负责派工，另有一张承包方交回的现场验收回执表把实测结果带回原派工，
值班员再用**同一份原派工**办理结清，未办地段留在原通知待补，不另发一笔派工。

- `GET /api/task/receipt-sheet/{id}`：按派工导出回执表（预填派工单号与田块），
  下载到现场填实测深度、旋耕次数、执行车辆后交回。
- `POST /api/tillagereceipt/import`：导入回执 CSV，原始请求体即文件内容
  （`Content-Type: text/csv`），也兼容 multipart 单文件和 JSON `{content}`。
  同一派工同一田块只保留一份实测：重复导入原文件记 `duplicates`，不重复计数；
  补交只补空字段，已结清地段保留首次回执、执行车辆和深度。
- `GET /api/tillagereceipt/export`、`GET /api/tillagereceipt/template`：回执清单导出与模板。
- `GET /api/task/evidence/{id}`、`GET /api/tillagesettle/evidence/{id}`：可办范围、
  已签收时点、缺项和受理中的整趟申请。
- `POST /api/tillagesettle/request/{id}`：先受理整趟结清申请；证据未齐时申请保留。
- `POST /api/tillagesettle/settle/{id}`：`mode=实测结清` 按已核实地段先行结清
  （`keep_request=true` 时保留原整趟申请）；`mode=整趟交割` 要求全部田块证据齐备，
  否则返回欠哪一行。不能用别的田块回执顶替，未齐备地段不会被标成已完成。
- 工作台上作业通知的行内动作“实测结清”“整趟交割”“整趟申请”走同一套服务，
  结清后回写作业单的实测进度、结清情况、待办说明和签收时点。
