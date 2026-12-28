# 写作评测独立站

唯一项目根目录E:/Codex/评测中台。入口http://127.0.0.1:8767，启动根目录start-writing.ps1。前端入口entry-writing.tsx，视图Writing.tsx，构建dist-writing；数据库、产物和新报告在instances/writing内，独立API与Worker，不读取数据评测运行库。

数据站模块不编入本站业务前端；公共App、样式与执行内核共用源码以统一修复，但不共用进程/运行库/产物。业务项目E:/AI/codex/writing-site仍是独立被测对象，不迁移、不编辑。

详情见docs/independent-sites.md，所有相对路径以唯一根目录为准。
