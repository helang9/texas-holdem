import { rankValue, suitOf, isValidCard } from './cards.js';

export const HAND_CATEGORIES = [
  '高牌', '一对', '两对', '三条', '顺子', '同花', '葫芦', '四条', '同花顺',
];

// 评估恰好 5 张牌，返回可比较的分数数组 [牌型, ...比较位]
export function evaluate5(cards) {
  const ranks = cards.map(rankValue).sort((a, b) => b - a);
  const flush = new Set(cards.map(suitOf)).size === 1;

  const unique = [...new Set(ranks)];
  let straightHigh = 0;
  if (unique.length === 5) {
    if (unique[0] - unique[4] === 4) straightHigh = unique[0];
    else if (unique.join() === '14,5,4,3,2') straightHigh = 5; // A-2-3-4-5
  }

  const counts = new Map();
  for (const r of ranks) counts.set(r, (counts.get(r) || 0) + 1);
  // 按张数降序，再按点数降序
  const groups = [...counts.entries()].sort((a, b) => b[1] - a[1] || b[0] - a[0]);
  const byGroup = groups.map(([r]) => r);
  const shape = groups.map(([, c]) => c).join('');

  if (straightHigh && flush) return [8, straightHigh];
  if (shape === '41') return [7, ...byGroup];
  if (shape === '32') return [6, ...byGroup];
  if (flush) return [5, ...ranks];
  if (straightHigh) return [4, straightHigh];
  if (shape === '311') return [3, ...byGroup];
  if (shape === '221') return [2, ...byGroup];
  if (shape === '2111') return [1, ...byGroup];
  return [0, ...ranks];
}

export function compareScores(a, b) {
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d !== 0) return d;
  }
  return 0;
}

function* combinations(arr, k, start = 0, picked = []) {
  if (picked.length === k) { yield picked; return; }
  for (let i = start; i <= arr.length - (k - picked.length); i++) {
    yield* combinations(arr, k, i + 1, [...picked, arr[i]]);
  }
}

// 从 5~7 张牌中找出最佳 5 张
export function bestHand(cards) {
  if (cards.length < 5 || cards.length > 7) throw new Error('需要 5 到 7 张牌');
  for (const c of cards) if (!isValidCard(c)) throw new Error(`无效的牌：${c}`);
  if (new Set(cards).size !== cards.length) throw new Error('存在重复的牌');

  let best = null;
  for (const combo of combinations(cards, 5)) {
    const score = evaluate5(combo);
    if (!best || compareScores(score, best.score) > 0) best = { cards: combo, score };
  }
  return { ...best, category: best.score[0], name: HAND_CATEGORIES[best.score[0]] };
}

// players: [{ id, hole: ['As','Kd'] }], board: 5 张公共牌
// 返回赢家 id 列表（平分底池时有多个）及每位玩家的最佳牌型
export function determineWinners(players, board) {
  const results = players.map((p) => ({ id: p.id, ...bestHand([...p.hole, ...board]) }));
  let top = null;
  for (const r of results) if (!top || compareScores(r.score, top) > 0) top = r.score;
  const winners = results.filter((r) => compareScores(r.score, top) === 0).map((r) => r.id);
  return { winners, results };
}
