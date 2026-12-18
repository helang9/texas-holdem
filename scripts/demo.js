import { createDeck, shuffle, formatCard, determineWinners } from '../src/index.js';

const deck = shuffle(createDeck());
const players = ['玩家1', '玩家2', '玩家3', '玩家4'].map((id) => ({ id, hole: [deck.pop(), deck.pop()] }));
const board = [deck.pop(), deck.pop(), deck.pop(), deck.pop(), deck.pop()];
const show = (cards) => cards.map(formatCard).join(' ');

console.log(`公共牌：${show(board)}\n`);
const { winners, results } = determineWinners(players, board);
for (const p of players) {
  const r = results.find((x) => x.id === p.id);
  console.log(`${p.id}  手牌 ${show(p.hole)}  →  ${r.name}（${show(r.cards)}）`);
}
console.log(`\n赢家：${winners.join('、')}`);
