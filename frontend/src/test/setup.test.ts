/**
 * Sanity test to verify test infrastructure is working.
 */
import { describe, it, expect } from 'vitest';

describe('Test Infrastructure', () => {
  it('should run vitest tests', () => {
    expect(1 + 1).toBe(2);
  });

  it('should have jest-dom matchers', () => {
    const element = document.createElement('div');
    element.textContent = 'Hello';
    document.body.appendChild(element);
    expect(element).toBeInTheDocument();
    document.body.removeChild(element);
  });
});
