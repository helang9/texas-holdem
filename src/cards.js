import { randomInt } from 'node:crypto';

// 牌面：rank + suit，例如 "As"（黑桃 A）、"Td"（方块 10）
export const RANKS = '23456789TJQKA';
export const SUITS = 'shdc'; // spades 黑桃, hearts 红心, diamonds 方块, clubs 梅花

const SUIT_SYMBOLS = { s: '♠', h: '♥', d: '♦', c: '♣' };

export function rankValue(card) {
  const v = RANKS.indexOf(card[0]);
  if (v < 0) throw new Error(`无效的牌：${card}`);
  return v + 2; // 2..14
}

export function suitOf(card) {
  const s = card[1];
  if (!SUITS.includes(s)) throw new Error(`无效的牌：${card}`);
  return s;
}

export function isValidCard(card) {
  return typeof card === 'string' && card.length === 2 &&
    RANKS.includes(card[0]) && SUITS.includes(card[1]);
}

export function createDeck() {
  const deck = [];
  for (const s of SUITS) for (const r of RANKS) deck.push(r + s);
  return deck;
}

// Fisher–Yates 洗牌，使用加密安全的随机数；可注入 rng 便于测试
export function shuffle(cards, rng = (n) => randomInt(n)) {
  const a = [...cards];
  for (let i = a.length - 1; i > 0; i--) {
    const j = rng(i + 1);
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

export function formatCard(card) {
  const r = card[0] === 'T' ? '10' : card[0];
  return r + SUIT_SYMBOLS[card[1]];
}
