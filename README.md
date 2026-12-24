# healthcheck-tool

A dependency-free Python watchdog that health-checks your own services over HTTP or TCP, backs off exponentially on failure, and restarts the service for you after repeated failures.

```console
$ python3 healthcheck.py watch --url https://example.com/health \
    --interval 60 --restart-after 3 \
    --restart-cmd "systemctl restart my-service"
[healthcheck] watching https://example.com/health (interval 60s)
[healthcheck] check failed (1), retry in 5s
[healthcheck] check failed (2), retry in 10s
[healthcheck] 3 consecutive failures, attempting restart
[healthcheck] running restart command: systemctl restart my-service
[healthcheck] restart command exited 0
[healthcheck] recovered after 3 failures
```

## Usage

```bash
# One-off checks (exit code 0 = healthy, 1 = not) — handy in scripts and CI
python3 healthcheck.py check-url https://example.com/health
python3 healthcheck.py check-port 127.0.0.1 8080

# Watch an HTTP endpoint; restart the service every 3 failed checks
python3 healthcheck.py watch --url https://example.com/health \
    --restart-cmd "systemctl restart my-service"

# Watch a TCP port instead; give up (exit 1) after 10 failures
python3 healthcheck.py watch --tcp 127.0.0.1:8080 --max-failures 10 \
    --restart-cmd "docker compose restart app"
```

Configuration can also come from the environment: `HEALTHCHECK_URL`,
`HEALTHCHECK_RESTART_CMD`. Python 3.9+, standard library only.

## How it behaves

- **Healthy:** checks every `--interval` seconds (default 60).
- **Failing:** retries with exponential backoff, 5s → 10s → 20s → … capped
  at 300s (`--base-delay` / `--cap-delay`). A struggling service or a
  rate-limited endpoint gets room to recover instead of being hammered on a
  fixed short interval.
- **Self-healing:** with `--restart-cmd`, the command runs every
  `--restart-after` consecutive failures (default 3). Because restart
  attempts are spaced by the same backoff, a service that cannot come up
  does not turn into a tight restart loop. Recovery resets both the failure
  counter and the backoff.
- **Liveness by port probe, not process name.** Inside wrapped environments
  (SSH/proot wrappers, CI runners) the wrapper's command line contains your
  whole check command, so `pgrep -f <pattern>` matches itself and always
  reports "alive" — a dead service then never gets restarted. Probing the
  TCP port (or the HTTP endpoint) cannot fool itself that way.
- **Judge liveness by probing, not by logs.** A stable service can log
  nothing for many hours; log freshness is not a health signal.

## Tests

```bash
python3 -m unittest discover -v
```

## 中文说明

通用版健康检查与自愈工具，零依赖（Python 3.9+ 标准库）：

- **健康检查**：HTTP 接口检查（`check-url`）和 TCP 端口探活（`check-port`），
  一次性检查用退出码表示结果，可直接嵌进脚本和 CI。
- **失败指数退避**：检查失败后按 5s → 10s → 20s … 退避重试，上限 300s，
  不会对故障中或被限流的服务雪上加霜。
- **服务自愈重启**：`watch` 模式连续失败达到 `--restart-after` 次（默认 3）
  就执行你给的重启命令（如 `systemctl restart my-service`、
  `docker compose restart app`）；重启尝试同样受退避间隔约束，不会陷入
  紧密重启循环；恢复后失败计数和退避自动重置。
- **端口探活优于查进程名**：包装环境里 `pgrep -f` 会匹配到检查命令自身、
  永远误报存活，探端口不会。

配置走命令行参数或环境变量 `HEALTHCHECK_URL` / `HEALTHCHECK_RESTART_CMD`，
代码里不带任何账号、token 或主机名。

## License

MIT. Maintained by [tvmmm.com](https://tvmmm.com).
