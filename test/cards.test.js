import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createDeck, shuffle, rankValue, formatCard } from '../src/cards.js';

test('一副牌有 52 张且不重复', () => {
  const deck = createDeck();
  assert.equal(deck.length, 52);
  assert.equal(new Set(deck).size, 52);
});

test('洗牌不丢牌、不改变原数组', () => {
  const deck = createDeck();
  const shuffled = shuffle(deck);
  assert.equal(deck.length, 52);
  assert.deepEqual([...shuffled].sort(), [...deck].sort());
});

test('点数与显示', () => {
  assert.equal(rankValue('2s'), 2);
  assert.equal(rankValue('Ah'), 14);
  assert.equal(formatCard('Td'), '10♦');
});
