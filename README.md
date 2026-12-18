# texas-holdem

德州扑克（Texas Hold'em）项目。目前包含一个零依赖的核心引擎：发牌、洗牌、牌型评估和比牌。

## Poker AI Lab

[协作记录与审核进度](lab/README.md) · [竞赛规则](lab/docs/ARENA.md) · [本轮独立审查任务](lab/CLAUDE.md)

离线研究与测试使用独立的 Python 环境，见 [安装及复现步骤](lab/README.md#本地复现)。原有 JavaScript 引擎可单独使用。

## 环境

- Node.js 20 或更高版本，无需安装任何依赖

## 使用

```bash
npm test        # 运行测试
npm run demo    # 随机发一局 4 人牌并比牌
```

```js
import { createDeck, shuffle, bestHand, determineWinners } from './src/index.js';

bestHand(['As', 'Ks', 'Qs', 'Js', 'Ts', '2d', '7c']).name; // '同花顺'
```

牌用两个字符表示：点数 `23456789TJQKA` + 花色 `s`(♠) `h`(♥) `d`(♦) `c`(♣)，例如 `As`、`Td`。

## 目录

```
src/cards.js       牌、整副牌、洗牌
src/evaluator.js   牌型评估（5~7 张取最佳 5 张）、比牌与平分
scripts/demo.js    命令行演示
test/              单元测试（node:test）
```

## 下一步

- 下注轮次（翻牌前 / 翻牌 / 转牌 / 河牌）与玩家动作（跟注、加注、弃牌、全下）
- 盲注、庄家位轮转、边池计算
- 界面（命令行、网页或多人联机）
