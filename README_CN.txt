Anneli_SAI2_BatchExporter v1.2.7 - ConfigKinds

这版在你当前可用基线上，新增了 config.json 选项：

  "export_kinds": ["main", "mask"]

作用：控制 run_all.bat / test_one.bat 对 sai2_batch_export.py 的 batch 导出时，导出哪些类型。

可选写法：
1. 同时导出 main 与 mask
   "export_kinds": ["main", "mask"]

2. 只导出 main
   "export_kinds": ["main"]

3. 只导出 mask
   "export_kinds": ["mask"]

说明：
- 这个选项只影响普通导出流程：run_all.bat、test_one.bat。
- preview_one.bat 仍然会同时生成 main / mask 两个预览文件，便于检查。
- run_automask_all.bat、test_automask_one.bat 不受 export_kinds 影响。
- AutoMask 仍然使用 auto_mask.py，并根据 auto_mask.source_folders（当前默认是 ["固定色", "100"]）生成红底黑图。

包内文件说明：
- sai2_batch_export.py   主导出脚本（已加入 export_kinds 支持）
- auto_mask.py           自动生成红黑 mask 的脚本
- export_one.ahk         你当前已验证可用的 AHK 导出脚本
- config.json            当前主配置
- config.base_working.json 你提供的原始工作配置备份

建议测试顺序：
1. 先设置 config.json 中 export_kinds
2. 运行 preview_one.bat 检查普通导出用的可见性
3. 运行 test_one.bat 检查单张普通导出
4. 运行 run_all.bat 进行批量导出
5. 如需红底黑 AutoMask，再运行 preview_automask_one.bat / test_automask_one.bat / run_automask_all.bat
