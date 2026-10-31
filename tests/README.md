# 测试分类与选择

测试按验证边界分类，不以文件名或目录名推断。每个收集到的测试节点最终恰有一个
`unit`／`integration`／`e2e` 边界标记；`e2e` 还必须恰有一个
`fake_model`／`real_model` 驱动标记。

## 边界

- **unit**：验证单个领域行为、算法或校验规则；快速、隔离，不启动真实 CLI、HTTP
  服务、Git、子进程或沙箱。读取临时文件、纯解析、纯格式化、源码结构检查和领域对象
  校验可以属于 unit。
- **integration**：验证模块与实际设施的协作，例如 controller 与 storage、真实
  CLI 单命令、HTTP 通道、真实 Git、真实子进程或沙箱；只运行受改动影响的组合。
  从单个公开 CLI 命令验证其协作属于 integration，不自动升级为 e2e。
- **e2e**：从公开入口（`main` 或 `openlibr ...`）验证完整业务链路和最终业务结果。
  必须标明驱动：
  - `fake_model`：由替身 Agent／harness 驱动完整链路；
  - `real_model`：由真实模型驱动完整链路。

## 选择命令

```bash
pytest -m unit
pytest -m integration
pytest -m "e2e and fake_model"
pytest -m "e2e and real_model"   # 当前没有 pytest 用例；真实实测单独记录
```

默认的 `pytest` 会执行全部已收集用例，即 unit、integration 和
fake_model 驱动的 e2e。`real_model` 当前为空，不能把 skip、替身或“没有失败”当作
真实模型验收。真实模型完整 `add → ask` 闭环的证据与默认测试分开记录，见
[两轮真实模型验收与中断恢复](../docs/research/real-model-acceptance-20261030.md)。

只做收集检查时使用 `--collect-only`，例如：

```bash
pytest --collect-only -q
pytest --collect-only -q -m unit
pytest --collect-only -q -m integration
pytest --collect-only -q -m "e2e and fake_model"
```

## 维护方式

- 同质模块在模块级写 `pytestmark = pytest.mark.unit`（或 `integration`／
  `e2e`）。
- 混合模块在模块级声明主要边界，并在少数不同边界的测试函数上显式覆盖，例如
  `@pytest.mark.unit`。`tests/conftest.py` 会把模块默认解析为该节点的唯一有效
  标记，因此 `-m` 选择不会同时命中两个边界。
- e2e 测试在函数级同时标注边界和驱动，例如：

  ```python
  @pytest.mark.e2e
  @pytest.mark.fake_model
  def test_complete_public_path(...):
      ...
  ```

- 当前代表性命中边界：
  - `tests/workflows/test_prompts.py`：纯提示词内容／映射为 unit，controller、
    storage、runner、HTTP 协作场景为 integration；
  - `tests/storage/test_library.py`：纯快照解析／严格加载为 unit，真实 Git
    提交和历史为 integration；
  - `tests/workflows/test_end_to_end.py`：公开 `main` 完成 add／ask 并断言最终
    业务结果的替身链路为 e2e + fake_model，其余 CLI 预检、runner、sandbox 和
    HTTP 协作为 integration。
  - `tests/test_installation.py`：真实 Bash、隔离 HOME、Config 初始化和 shell 命令接入
    为 integration；pip 使用替身，不卸载测试机程序，也不作为模型工作流验收。
- 不新增测试类框架，不按源码字符串猜测分类。`pyproject.toml` 注册五个标记并启用
  `--strict-markers`；`tests/conftest.py` 在收集时拒绝未分类、多边界、e2e 缺少
  驱动标签，以及非 e2e 携带驱动标签的节点。

统一安装管理入口 `scripts/setup.sh` 的定向验证：

```bash
python -m pytest -q tests/test_installation.py
# 在仓库根目录执行 LibView 安装测试（未安装开发包时显式指定源码路径）：
PYTHONPATH="$PWD:$PWD/libview/backend" python -m pytest -q libview/backend/tests/test_installation.py
```

根目录用例覆盖英文安装／卸载组件脚本、交互入口、真实 Git 祖先关系、未知版本、
修改工作树与成功／失败回执；LibView 用例覆盖构建、全范围预检查、缺失依赖安装与逆序卸载。
它们均为 integration，使用替身 pip、隔离 HOME，不修改宿主机实际软件包。

## 数量基线（移除会话总时限时的历史收集结果，不代表当前数量或执行通过）

```text
534 collected
160 unit
366 integration
8 e2e + fake_model
0 e2e + real_model
```

分类依据是验证边界，不是文件名。数量只用于核对选择机制；通过数不能替代 UML
职责符合性验收或真实模型业务实测。
