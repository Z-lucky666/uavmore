# uav-more

无人机端/Jetson 端工程。当前版本用于模拟/部署 UAV Agent，配合 `qgc-more` 电脑端验证 A2A 任务下发、状态回传和视觉处理闭环。

图像拼接和 YOLOv8 目标检测已经在 `uav-more` 本地执行，不依赖电脑端的 `qgc-more` 图像服务。

## 目录

```text
run_uav_agent.py      UAV Agent + A2A API
run_companion_auth.py Jetson/P900 伴随计算机认证节点
security_uav_auth.py  UAV-Lock v1.0 认证协议
vision_service.py     无人机端本地图像拼接与 YOLOv8 检测
image/                无人机端待处理图片目录
image/result/         拼接图、检测图、detections.json 输出目录
models/yolov8l.pt     YOLOv8 检测模型
```

## 运行

```bat
E:\conda-envs\qgc-more\python.exe run_uav_agent.py --agent-id uav1 --port 8201
```

本机三架无人机模拟：

```bat
E:\conda-envs\qgc-more\python.exe run_uav_agent.py --agent-id uav1 --port 8201
E:\conda-envs\qgc-more\python.exe run_uav_agent.py --agent-id uav2 --port 8202
E:\conda-envs\qgc-more\python.exe run_uav_agent.py --agent-id uav3 --port 8203
```

Jetson 上示例：

```bash
cd ~/uav-more
python3 -m pip install -r requirements.txt
python3 run_uav_agent.py --agent-id uav1 --host 0.0.0.0 --port 8201
```

## 实机安全接入

仿真器不需要部署到无人机端。真实接入时，Jetson/无人机端只需要按任务能力运行 `run_uav_agent.py`，并在需要 UASMS 安全认证时额外运行 `run_companion_auth.py`。

### 只验证伴随认证

适合先检查 P900 双向链路和 UAV-Lock 认证是否跑通：

```bash
python3 run_companion_auth.py \
  --transport serial \
  --system-id 1 \
  --component-id 191 \
  --password px4pass123 \
  --serial-port /dev/serial/by-id/你的P900机载端串口 \
  --baudrate 115200 \
  --heartbeat
```

### 完整飞控桥接

适合实机飞控接入。Jetson 位于飞控 TELEM 串口和 P900 机载端之间，同时透传 MAVLink 并响应认证挑战：

```bash
python3 run_companion_auth.py \
  --transport serial \
  --system-id 1 \
  --component-id 191 \
  --password px4pass123 \
  --serial-port /dev/serial/by-id/你的P900机载端串口 \
  --baudrate 115200 \
  --fc-serial-port /dev/serial/by-id/你的飞控串口 \
  --fc-baudrate 921600
```

电脑端仍运行 `qgc-more`，地面 P900 串口转 UDP 到安全代理入口 `127.0.0.1:14500`。QGC 监听 `14550`，控制回传到 `14540`。前端启用加密和认证解锁时，密码必须与 `--password` 一致。

电脑端 `qgc-more` 指向 Jetson：

```bash
set UAV_MORE_URL=http://192.168.3.104:8201
```

或在启动 `mission_orchestrator.py` 前设置同名环境变量。

当前项目默认按图传网络配置：

```text
地面站电脑：192.168.3.103
地面站图传侧：192.168.3.10
无人机端 Windows 电脑：192.168.3.104
无人机端图传侧：192.168.3.2
电脑端访问无人机端：http://192.168.3.104:8201
```

## 接口

- `GET /health`
- `GET /agent-card`
- `GET /state`
- `POST /a2a/tasks/send`

当前支持任务：

- `image_stitch_detect`
- `report_status`
- `take_photo`
- `return_home`
- `hover`

## 验证

把无人机拍摄图片放入：

```text
uav-more/image
```

然后执行：

```bash
python3 -c "from pathlib import Path; from vision_service import run_pipeline; print(run_pipeline(Path('image').resolve())['detection_summary'])"
```

输出会生成：

```text
uav-more/image/result/stitch.jpg
uav-more/image/result/detect.jpg
uav-more/image/result/detections.json
```
