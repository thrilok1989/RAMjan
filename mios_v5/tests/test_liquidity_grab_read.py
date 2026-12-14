import ast, pandas as pd, numpy as np
import pathlib
src=(pathlib.Path(__file__).resolve().parents[2] / 'vob_minimal.py').read_text(encoding='utf-8')
fn=[n for n in ast.parse(src).body if isinstance(n,ast.FunctionDef) and n.name=='_liquidity_grab_read'][0]
ns={'np':np}
exec(compile(ast.Module([fn],[]),'x','exec'),ns)
grab=ns['_liquidity_grab_read']

def base(n,px):
    r=[];p=px
    for i in range(n):
        o=p; c=p+(1 if i%2 else -1)*1.5
        r.append((o,max(o,c)+1,min(o,c)-1,c)); p=c
    return r

def mk(rows, with_dt=True, yesterday=True, vol=None):
    d=pd.DataFrame(rows,columns=['open','high','low','close'])
    if vol is not None: d['volume']=vol
    if with_dt:
        t=pd.date_range('2026-12-14 09:15',periods=len(d),freq='1min',tz='Asia/Kolkata')
        d['datetime']=t
        if yesterday:
            y=[];p=24300.0
            for k in range(375):
                o=p;c=p+0.4;y.append((o,c+1,o-1,c));p=c
            yd=pd.DataFrame(y,columns=['open','high','low','close'])
            yd['volume']=0
            yd['datetime']=pd.date_range('2026-12-13 09:15',periods=375,freq='1min',tz='Asia/Kolkata')
            if vol is not None: yd['volume']=1000.0
            d=pd.concat([yd,d],ignore_index=True)
    return d


MEM = {'prev_high': 24560.0, 'prev_low': 24400.0}
OPT = {'df_summary': pd.DataFrame({
    'Strike': [24400, 24450, 24500, 24550, 24600],
    'changeinOpenInterest_PE': [2e5, 6e5, 5e5, 1e5, 0],
    'changeinOpenInterest_CE': [0, 0, 1e5, 2e5, 3e5]})}


def _long_rows(extra=None):
    r = base(30, 24500)
    r += [(24498, 24499, 24488, 24499.5), (24499.5, 24516, 24499, 24514),
          (24514, 24524, 24508, 24520)]
    r += extra or [(24520, 24521, 24516, 24518), (24518, 24519, 24517, 24518)]
    return r


def _lab(res):
    return {c[0]: c[1] for c in res['checks']}


def test_opening_range_low_sweep_is_found_without_any_passed_pools():
    res = grab(mk(_long_rows()), 24518, {}, regime='UP', option_data=OPT, mem=MEM,
               fut_oi={'futures_oi_state': 'Long Build-up'}, oi_floor=(24500.0, 50.0))
    assert res['status'] == 'CONFIRMED' and res['side'] == 'long'
    assert res['pool']['kind'] == 'OR-low'
    lab = _lab(res)
    assert lab['OI change'] and lab['Futures OI'] and lab['15m/1h trend'] and lab['Fair value gap']
    assert lab['Key session window'] is True


def test_breakdown_below_a_pool_spot_has_already_passed_is_FAILED():
    r = base(40, 24500) + [(24498, 24499, 24480, 24495), (24495, 24496, 24470, 24472),
                           (24472, 24474, 24466, 24468), (24468, 24469, 24467, 24468)]
    res = grab(mk(r), 24468, {'above': [], 'below': []},
               mem={'prev_high': 24600.0, 'prev_low': 24490.0}, regime='DOWN')
    assert res['status'] == 'FAILED'


def test_quiet_market_reports_nothing():
    assert grab(mk(base(60, 24520)), 24520, {}, mem=MEM)['status'] == 'NONE'


def test_swept_but_no_displacement_is_FORMING():
    r = base(40, 24500) + [(24498, 24499, 24480, 24494.5)] + [(24494.5, 24496, 24493, 24495)] * 3 \
        + [(24495, 24496, 24494, 24495)]
    res = grab(mk(r), 24495, {'below': [{'price': 24490.0, 'kind': 'eq-lows', 'touched': True}],
                              'above': []}, mem=MEM, regime='UP')
    assert res['status'] == 'FORMING'


def test_bearish_pdh_sweep_with_opposing_context_is_graded_down():
    r = base(150, 24500)
    r += [(24500 + 5 * k, 24500 + 5 * k + 6, 24500 + 5 * k - 0.5, 24500 + 5 * k + 5) for k in range(11)]
    r += [(24556, 24572, 24555, 24556), (24556, 24557, 24535, 24538),
          (24538, 24540, 24520, 24522), (24522, 24523, 24521, 24522)]
    res = grab(mk(r), 24522, {'above': [], 'below': []}, mem=MEM, regime='DOWN',
               fut_oi={'futures_oi_state': 'Short Covering'})
    assert res['status'] == 'CONFIRMED' and res['side'] == 'short'
    lab = _lab(res)
    assert lab['Futures OI'] is False and lab['Midday sweep (weak)'] is False
    assert lab['15m/1h trend'] is False


def test_yesterdays_bars_never_count_as_a_sweep_today():
    res = grab(mk(base(26, 24500)), 24500,
               {'below': [{'price': 24100.0, 'kind': 'PDL', 'touched': True}], 'above': []}, mem=MEM)
    assert res['status'] == 'NONE'


def test_retest_and_volume_paths():
    r = _long_rows([(24520, 24521, 24499.5, 24503), (24503, 24512, 24501, 24510),
                    (24510, 24511, 24509, 24510)])
    vol = [100.0] * len(r)
    vol[30] = 400.0
    lab = _lab(grab(mk(r, vol=vol), 24510, {}, mem=MEM))
    assert lab['Retest holds'] is True and lab['Volume spike'] is True


def test_heavy_opposite_writing_overhead_is_flagged():
    cap = {'df_summary': pd.DataFrame({'Strike': [24450, 24500, 24550, 24600],
                                       'changeinOpenInterest_PE': [1e5, 1e5, 0, 0],
                                       'changeinOpenInterest_CE': [0, 0, 9e5, 9e5]})}
    assert grab(mk(_long_rows()), 24518, {}, mem=MEM, option_data=cap)['oi_cap'] is True


def test_missing_inputs_never_raise():
    assert grab(None, 24500, {}) is None
    assert grab(mk(base(5, 24500), with_dt=False), 24500, {}) is None
    assert grab(mk(_long_rows(), with_dt=False), 24518, {}, mem=MEM)['status'] in ('CONFIRMED', 'FORMING', 'NONE')
