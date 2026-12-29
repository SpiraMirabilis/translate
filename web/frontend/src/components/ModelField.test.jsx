// @vitest-environment jsdom
import { useState } from 'react'
import { afterEach, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import ModelField from './ModelField'

afterEach(cleanup)

it.each([null, undefined, false, {}])('renders a non-string saved override as an empty model (%j)', value => {
  render(<ModelField providers={[]} label="Translation" value={value} options={[]} onChange={() => {}} />)
  expect(screen.getByRole('textbox').value).toBe('')
  expect(screen.queryByLabelText('Translation reasoning effort')).toBeNull()
})

it('preserves effort on outside clicks and clears it on default or model change', () => {
  const providers = [{ name: 'codex', effort_rules: [['^gpt', ['low', 'high']]] }]
  function Form() {
    const [value, set] = useState('codex:gpt-6.3-astra')
    return <>
      <ModelField providers={providers} label="Translation" value={value} onChange={set} options={[]} />
      <output>{value}</output>
    </>
  }
  render(<Form />)
  const effort = screen.getByLabelText('Translation reasoning effort')
  fireEvent.change(effort, { target: { value: 'high' } })
  fireEvent.mouseDown(document.body)
  expect(screen.getByRole('status').textContent).toBe('codex:gpt-6.3-astra#effort=high')
  fireEvent.change(effort, { target: { value: '' } })
  expect(screen.getByRole('status').textContent).toBe('codex:gpt-6.3-astra')
  fireEvent.change(effort, { target: { value: 'low' } })
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'codex:gpt-6-luna' } })
  expect(effort.value).toBe('')
})
