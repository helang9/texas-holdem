import { test } from 'node:test';
import assert from 'node:assert/strict';
import { bestHand, determineWinners, compareScores } from '../src/evaluator.js';

const name = (cards) => bestHand(cards).name;
const cmp = (a, b) => Math.sign(compareScores(bestHand(a).score, bestHand(b).score));

test('识别各种牌型', () => {
  assert.equal(name(['As', 'Ks', 'Qs', 'Js', 'Ts']), '同花顺');
  assert.equal(name(['9h', '9d', '9s', '9c', '2h']), '四条');
  assert.equal(name(['9h', '9d', '9s', '2c', '2h']), '葫芦');
  assert.equal(name(['Ah', '9h', '7h', '4h', '2h']), '同花');
  assert.equal(name(['9h', '8d', '7s', '6c', '5h']), '顺子');
  assert.equal(name(['9h', '9d', '9s', '6c', '5h']), '三条');
  assert.equal(name(['9h', '9d', '6s', '6c', '5h']), '两对');
  assert.equal(name(['9h', '9d', '7s', '6c', '5h']), '一对');
  assert.equal(name(['Ah', '9d', '7s', '6c', '4h']), '高牌');
});

test('A-2-3-4-5 是最小的顺子', () => {
  assert.equal(name(['Ah', '2d', '3s', '4c', '5h']), '顺子');
  assert.equal(cmp(['Ah', '2d', '3s', '4c', '5h'], ['2h', '3d', '4s', '5c', '6h']), -1);
  assert.equal(name(['As', '2s', '3s', '4s', '5s']), '同花顺');
});

test('7 张牌中选出最佳 5 张', () => {
  const r = bestHand(['As', 'Ks', '2d', 'Qs', '7c', 'Js', 'Ts']);
  assert.equal(r.name, '同花顺');
  assert.deepEqual([...r.cards].sort(), ['As', 'Js', 'Ks', 'Qs', 'Ts']);
});

test('同牌型按踢脚比较', () => {
  assert.equal(cmp(['Ah', 'Ad', 'Ks', '7c', '4h'], ['As', 'Ac', 'Qs', '7d', '4d']), 1);
  assert.equal(cmp(['Kh', 'Kd', '5s', '5c', '2h'], ['Ks', 'Kc', '5h', '5d', '3d']), -1);
  assert.equal(cmp(['Ah', 'Kd', '9s', '7c', '4h'], ['As', 'Kc', '9h', '7d', '4d']), 0);
});

test('比牌：单一赢家与平分底池', () => {
  const board = ['2h', '7d', '9c', 'Js', 'Kd'];
  const r1 = determineWinners([
    { id: 'A', hole: ['Kh', 'Ks'] },
    { id: 'B', hole: ['Jh', 'Jd'] },
  ], board);
  assert.deepEqual(r1.winners, ['A']);

  const playBoard = ['Ah', 'Kd', 'Qc', 'Js', 'Td'];
  const r2 = determineWinners([
    { id: 'A', hole: ['2c', '3c'] },
    { id: 'B', hole: ['4h', '5h'] },
  ], playBoard);
  assert.deepEqual(r2.winners, ['A', 'B']);
});

test('非法输入会报错', () => {
  assert.throws(() => bestHand(['As', 'As', 'Kd', 'Qc', 'Js']));
  assert.throws(() => bestHand(['As', 'Kd', 'Qc', 'Js']));
  assert.throws(() => bestHand(['Xs', 'Kd', 'Qc', 'Js', 'Tc']));
});
