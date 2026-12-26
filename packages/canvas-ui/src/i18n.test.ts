import { expect, it } from 'vitest';
import { busToggleLabel, strings } from './i18n';

it('localizes actions and retains RTL terminology', () => {
  expect(strings('en').syncedLine('verilog', 9)).toBe('Synced · Wrapper Line 9');
  expect(strings('zh').syncedLine('verilog', 9)).toBe('已同步 · RTL 第 9 行');
  expect(strings('en').syncedLine('yaml', 9)).toBe('Synced · YAML Line 9');
  expect(strings('zh').syncedLine('yaml', 9)).toBe('已同步 · YAML 第 9 行');
  expect(strings('zh').smartConnect).toBe('智能连线');
  expect(strings('zh').wrapper).toBe('Wrapper');
  expect(strings('zh').openRtl).toContain('RTL');
  expect(strings('zh').openYaml).toContain('YAML');
  expect(strings('zh').promoteTop).toBe('↗ 引出');
  expect(strings('en').promoteTop).toBe('↗ Top');
  expect(strings('zh').top_inputs).toBe('TOP INPUTS');
  expect(strings('zh').top_outputs).toBe('TOP OUTPUTS');
  expect(strings('zh').top_inouts).toBe('TOP INOUTS');
  expect(strings('zh').verilatorRunning).toContain('Verilator');
  expect(busToggleLabel('en', false)).toBe('Fold Buses');
  expect(busToggleLabel('en', true)).toBe('Unfold Buses');
  expect(busToggleLabel('zh', false)).toBe('折叠总线');
  expect(busToggleLabel('zh', true)).toBe('总线已折叠');
});

it('uses Tie 值 and Float (NC) for Chinese pin annotations', () => {
  const copy = strings('zh');
  expect(copy).toMatchObject({
    tiePin: '⊥ Tie 值', tieOffValue: 'Tie 值', applyTieOff: '应用 Tie 值', clearTieOff: '清除 Tie 值',
    floatPin: '⊘ NC', floating: 'Float (NC)', unmarkFloating: 'Float (NC) — 点击取消',
  });
  expect(JSON.stringify(copy)).not.toContain('\u7ed1值');
});
