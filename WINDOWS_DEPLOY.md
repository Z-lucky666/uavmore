# uav-more Windows 无人机端部署

当前部署关系：

```text
地面站电脑：192.168.3.103
地面站图传侧：192.168.3.10
无人机端 Windows 电脑：192.168.3.104
无人机端图传侧：192.168.3.2
无人机端服务地址：http://192.168.3.104:8201
```

## 1. 安装依赖

在无人机端 Windows 电脑上解压本部署包，进入 `uav-more` 目录，运行：

```bat
install_windows_deps.bat
```

## 2. 启动无人机端

运行：

```bat
start_uav1_windows.bat
```

该脚本会启动：

```text
uav1
0.0.0.0:8201
```

## 3. 防火墙

如果地面站电脑访问失败，请在无人机端 Windows 防火墙放行 TCP 端口：

```text
8201
```

## 4. 连通性测试

在地面站电脑浏览器打开：

```text
http://192.168.3.104:8201/health
http://192.168.3.104:8201/agent-card
```

能看到 JSON 返回即表示电脑端可以访问无人机端。

## 5. 图像处理

把待拼接/检测图片放到：

```text
uav-more/image
```

处理结果会输出到：

```text
uav-more/image/result
```
