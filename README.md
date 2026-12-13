# Kasumi Light PCB

Kasumi Light PCB 是一块以人物图案和透光 LED 为主题的 USB-C 供电 PCB。当前设计为 Rev C，使用 KiCad 10 制作，板尺寸为 70 × 95 mm。

![Rev C 正面预览](assets/front_revC.png)

## 项目文件

- `Kasumi_LightPCB.kicad_pro`：KiCad 项目，包含原理图和 PCB 设计。
- `Kasumi_LightPCB_RevC_Gerbers.zip`：Rev C 生产文件；仓库也保留 Rev A 和 Rev B 的 Gerber 文件。
- `BOM.csv`：物料清单。
- [打样说明](打样说明.txt)：制造工艺、装配、首样检查和设计验证说明。
- `Kasumi.pretty/`：项目使用的自定义封装；`scripts/` 包含设计和验证脚本。

使用 KiCad 打开项目文件，制造前请阅读打样说明并自行核对生产文件和元件规格。

## 许可证

本项目以 [GNU Affero General Public License v3.0](LICENSE) 发布。第三方素材的权利仍属于各自权利人；使用人物图案时请确认相应授权。
