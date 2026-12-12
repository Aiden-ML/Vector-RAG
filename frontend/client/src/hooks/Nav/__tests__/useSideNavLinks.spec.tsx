import { createElement } from 'react';
import { act, renderHook } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import type { ReactNode } from 'react';
import useSideNavLinks from '../useSideNavLinks';

jest.mock('~/lib/assets/lazy', () => ({ lazyWithRecovery: () => () => null }));

function renderLinks() {
  return renderHook(
    () => ({
      links: useSideNavLinks({
        keyProvided: true,
        interfaceConfig: {},
        endpointsConfig: {},
        includeHidePanel: false,
      }),
      pathname: useLocation().pathname,
    }),
    {
      wrapper: ({ children }: { children: ReactNode }) =>
        createElement(MemoryRouter, { initialEntries: ['/chat'] }, children),
    },
  );
}

describe('useSideNavLinks', () => {
  it.each([
    ['data-assets', '/assets'],
    ['eval-dashboard', '/evals'],
  ])('opens and exits the %s page via the same rail entry', (id, target) => {
    const { result } = renderLinks();
    const findLink = () => result.current.links.find((link) => link.id === id);

    expect(findLink()).toMatchObject({ navigates: true, onClick: expect.any(Function) });
    expect(findLink()?.Component).toBeUndefined();

    act(() => findLink()?.onClick?.());
    expect(result.current.pathname).toBe(target);
    act(() => findLink()?.onClick?.());
    expect(result.current.pathname).toBe('/chat');
  });

  it('keeps the agent builder, MCP servers and Skills as panels', () => {
    const { result } = renderLinks();
    const panels = result.current.links.filter((link) => link.Component);
    expect(panels.map((link) => link.id)).toEqual(['agents', 'mcp-builder', 'skills']);
    expect(panels.every((link) => !link.navigates && !link.onClick)).toBe(true);
  });
});
