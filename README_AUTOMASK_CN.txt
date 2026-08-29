Anneli SAI2 Batch Exporter - AutoMask v1.2.6 Rebased
=====================================================

这一版不是继续修改最近失败的 AHK，而是重新基于用户提供并确认“正确解决问题”的版本构建。

【保持原样的基线文件】
- sai2_batch_export.py：直接使用用户上传的工作版本
- export_one.ahk：直接使用用户上传的工作版本，不做任何 AutoMask 专用修改
- config.base_working.json：用户上传的原始工作配置备份

【AutoMask 新增功能】
- 默认把“固定色”和“100”同时作为 mask 来源
- 在临时 SAI2 中只保留通往这些来源的路径
- 隐藏其他无关兄弟层
- 关闭选中来源自身的 clipping flag（避免 100 剪切到 95 或其他底层）
- 保持来源内部子图层的原结构和可见状态
- SAI2 导出临时透明 PNG 后，仅使用 Alpha 生成最终：红色背景 + 黑色前景 mask
- 如果某个 pose 完全不存在任何配置的来源，则直接生成整张纯红 mask

【输出目录】
output_auto_mask\LBS\<Pose>\Anneli_Arm_LBS_<direction>m.png

【推荐测试】
1. 首次使用运行 setup_pillow.bat
2. 运行 preview_automask_one.bat，手动检查临时 SAI2
3. 运行 test_automask_one.bat，只测试 south / ArmStraightA
4. 确认自动导出、自动关闭“不保存”以及最终 mask 都正常后，再运行 run_automask_all.bat

重要：
- 保持英文输入法；已知中文输入法可能干扰 Ctrl+Shift+P 和 Alt+N。
- 不要修改 export_one.ahk，除非重新发现明确的基线问题。
- 当前活动 config.json 保留了原工作配置中的 SAI2/AHK 路径、快捷键和全部时间参数，只额外加入 AutoMask 配置。
