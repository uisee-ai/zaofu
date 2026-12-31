# 同步 dev_nightly_1225

> 状态: active

- 合并远端同名分支并保留全部本地提交 -> verify: 双方原始提交均为新 HEAD 祖先，未改写历史。
- 解决 Main Agent、Swarm 和审批的冲突 -> verify: 保留原始 HTML 预览、协作验收、按需读取与逐项写入审批，联合验证两侧行为。
- 对远端基线验证并推送 -> verify: 检查通过后仅推送同名分支，核对远端 SHA 和工作区。
