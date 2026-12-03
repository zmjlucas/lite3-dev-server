# Lite3 App 三档速度与当前速度限制调查

调查日期：2026-11-30。本文记录实现前对公开厂商资料和基线代码的调查，调查过程未连接机器人或下发运动指令。

SDK 0.8.0 retains `SetSpeed("low" | "medium" | "high")` and sends autonomous translation commands of 0.1 / 0.15 / 0.2 m/s. See the [current action contract](DEV_SERVER.md#predefined-dog-actions) for migration and hardware validation. The research below records earlier code behavior and recommendations.

## 已确认的三档速度

云深处编写的《Jueying Lite3-AI User Manual V1.0.3-0》（封面日期 2025/5/20）第 7 页列出了以下 **步态最大速度**：

| App 档位 | 手册中的步态最大速度 | 换算 | 相对当前前后速度上限 0.2 m/s |
| --- | --- | --- | --- |
| 慢 / Slow | 0.5 m/s | 1.8 km/h | 2.5 倍 |
| 中 / Medium | 1.3 m/s | 4.68 km/h | 6.5 倍 |
| 快 / Fast | 2.5 m/s | 9 km/h | 12.5 倍 |

来源：[厂商手册 PDF，第 7 页](https://www.deeprobotics.us/wp-content/uploads/2025/08/Jueying-Lite3-AI-User-Manual-V1.0.3-0.pdf#page=7)。已下载原 PDF，并渲染页面核对三个数值及表头。表中原文使用 “Max Speed”，页脚说明数据来自理想条件，实际结果可能有偏差。

同一本手册第 12 页 §2.3.3 的 App 截图与说明把 Slow / Medium / Fast 放在 **Flat 平地步态、NRM 普通身高** 下；Crawl 爬行状态使用自己的默认速度。因此三档数字应理解为对应平地步态的最大速度，实际运动还受摇杆输入等因素影响。[厂商手册 PDF，第 12 页](https://www.deeprobotics.us/wp-content/uploads/2025/08/Jueying-Lite3-AI-User-Manual-V1.0.3-0.pdf#page=12)

### 版本与证据边界

- 上述数值直接来自 Lite3-AI 版手册。已核对的 Lite3 Pro 手册 V1.0.7-0（2024/03/26）第 12 页同样给出 Flat + NRM 三档选择；该 Pro 手册的规格页没有列出三档最大速度。因此可确认厂商发布过这组档位数值，用户当前机器的具体型号与固件是否完全采用相同参数，还需要本机资料或实测确认。[Pro 厂商手册](https://www.deeprobotics.us/wp-content/uploads/2025/08/Jueying-Lite3-Pro-User-Manual-V1.0.7-0.pdf#page=14)
- 三档表只标注步态最大速度，未进一步列出前进、后退、侧移、旋转各自的上限，也没有给出摇杆量到速度的映射公式。
- 数值来源是厂商编写、托管于 `deeprobotics.us` 的手册；中文官方开发者中心另有接口定义，可相互核对控制方式。未将经销商说明或产品宣传中的整机最高速度用作三档数值依据。

## 中文官方开发者文档中的控制方式

[运动控制状态接口](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/state/)将三档定义为平地步态切换：

| 平地步态 | 切换指令 | `robot_gait_state` |
| --- | --- | --- |
| 慢速 | `0x21010300` | 0 |
| 中速 | `0x21010307` | 4 |
| 快速 | `0x21010303` | 5 |

同页的轴指令章节给出摇杆取值范围 `[-32767, 32767]`、各轴死区，以及轴指令控制移动方向和速度的说明。该页没有给出每个档位下轴指令到 m/s 的转换关系。

其“速度接口”章节为导航模式给出另一组数值范围：

| 速度分量 | 导航速度接口允许范围 |
| --- | --- |
| x 轴线速度 | -1.0 至 1.0 m/s |
| y 轴线速度 | -0.5 至 0.5 m/s |
| 偏航角速度 | -1.5 至 1.5 rad/s |

来源：[官方运动控制状态接口，速度接口](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/state/#速度接口)。[高级运动控制接口](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/advanced/#控制模式切换接口)说明导航模式响应感知主机速度指令，手动模式响应遥控器速度指令。这些控制路径的限值需要分别解释。

官方[版本更新说明](https://developer.deeprobotics.cn/docs/lite3/guide/software/release-notes/#运动主机通信)注明运动主机通信文档适用于 `jy_exe_87（20230531）`，并列出到 V1.0.7（2024/5/15）的通信手册修订。因此在线文档可以作为当前开发所用协议的参考，具体机器的固件兼容性仍需核对。

## 本项目 0.2 m/s 限制的来源

核对基线为当前工作树 `07aef28`。限速属于项目自身的控制策略，代码中存在以下约束：

| 位置 | 当前行为 |
| --- | --- |
| [服务端 `control.py`](../src/control.py)，第 43–48、431、452 行 | `vx` ±0.2 m/s、`vy` ±0.1 m/s、`yaw` ±0.3 rad/s；动作和原始速度请求均受限 |
| [SDK `validation.py`](../src/lite3_dev_server/validation.py)，第 12、45–52 行 | SDK 保留同样的本地上限，并取本地上限与服务端声明值中的较小值 |
| [起立后的准备流程](../src/control.py)，第 615–627 行 | 固定发送移动模式、低速步态 `0x21010300`、自主模式 |
| [反馈就绪判断](../src/dog_state.py)，第 187–206 行 | 定时动作所需的运动就绪状态要求 `gait_state == 0`，对应平地低速步态 |
| [控制页面](https://github.com/zmjlucas/lite3-dev-server/blob/7d060a5d7e9f76b5cfe80b18be334d43bbe88528/src/web/control.html)，第 104、415 行 | 平移动作输入框另有 0.2 m/s 上限 |

三项速度上限均为上述官方导航接口范围的 20%；当前前后速度上限相当于手册慢档最大速度的 40%。Git 历史显示这组服务端限值由 `3fad885`（2026-11-27，首次加入开发服务器控制功能）引入，提交中的 `docs/DEV_SERVER.md` 将其列为 Server limit。

此次在本地调用纯参数校验函数进行了核对，全程没有网络请求：

| 离线校验 | 结果 |
| --- | --- |
| `validate_dog_action('forward', speed=0.2, duration=1.0)` | 接受 |
| 相同调用，`speed=0.21` 或 `0.5` | 拒绝，允许上限 0.2 |
| `validate_velocity(vx=0.5, limits={'vx':1.0, 'vy':0.5, 'yaw':1.5, 'ttl':0.5})` | 仍被 SDK 的 ±0.2 本地上限拒绝 |

因此后续提高上限需要同步检查服务端、SDK 校验和页面输入约束。当前[状态解码](../src/dog_state.py)第 27–53 行校验了速度遥测的数值有效性，但返回结果仅保留基本状态、步态、运动状态和平衡标志；HTTP 状态中的命令速度不能用作实测速度证据。

## 对调整速度上限的含义

现有证据支持把 **0.5 m/s** 作为后续讨论前后速度上限时的候选值：它与已发布的慢速步态最大速度一致，也落在导航速度接口的 x 轴范围内。此处属于工程建议，尚未验证用户机器在当前负载、地面和固件下的实际响应。

若希望采用中速 1.3 m/s 或快速 2.5 m/s，需要先明确可用控制路径与步态配合；两者均超过上述导航 x 轴速度接口的文档范围。单凭 App 可选中、快档，无法证明现有导航速度指令支持同样的最大速度。

调整前需要补齐的关键证据是当前机器型号与运动固件版本、实际低速步态的速度响应，以及提高速度后的停止延迟和停止距离。侧移和旋转的上限应单独评估，三档表没有提供它们的数值依据。

调查阶段建议保留原有 0.2 m/s 上限，将 0.5 m/s 列为下一轮验证的候选值。验证时需分别确认前进和后退的实际响应；手册的通用最大速度表尚不足以证明两者具有相同上限。调查阶段仅新增本记录，未进行固件查询、硬件运动试验、部署或提交。
