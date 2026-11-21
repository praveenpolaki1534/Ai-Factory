import { describeAgent } from './api';
import { modernZone, timeZoneOptions } from './regional';

describe('regional options', () => {
  it('lists time zones by their current names, so "Kolkata" is found', () => {
    expect(modernZone('Asia/Calcutta')).toBe('Asia/Kolkata');
    const values = timeZoneOptions().map((option) => option.value);
    expect(values).toContain('UTC');
    expect(values).not.toContain('Asia/Calcutta');
    if (values.length > 2) expect(values).toContain('Asia/Kolkata');
  });

  it('names a browser from its User-Agent', () => {
    expect(describeAgent('Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0').name).toBe('Edge on Windows');
    expect(describeAgent('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Version/18.0 Mobile Safari/604.1')).toEqual({
      name: 'Safari on iPhone',
      mobile: true,
    });
    expect(describeAgent(null).name).toBe('Unknown browser');
  });
});
