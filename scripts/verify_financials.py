"""Independent source-data calculation; does not import nwg_consolidation."""
import csv,json,sys
from collections import defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path
data=Path(sys.argv[1]) if len(sys.argv)>1 else Path("data")
output=Path(sys.argv[2]) if len(sys.argv)>2 else Path("output")
def read(name):
    with (data/name).open(newline='') as f: return list(csv.DictReader(f))
def total(a):return sum(a,D(0))
def q(a):return a.quantize(D('.01'), rounding=ROUND_HALF_UP)
def printq(key,val):print(f'{key}: {q(val)}')
rates={(r['base_currency'],r['quote_currency'],r['rate_type']):D(r['rate']) for r in read('fx_rates.csv')}
usdavg=rates['GBP','USD','average']; usdclose=rates['GBP','USD','closing']
def inr_rate(kind):
    direct=rates.get(('GBP','INR',kind))
    return direct if direct is not None else rates['GBP','USD',kind]*rates['USD','INR',kind]
inrclose=inr_rate('closing'); inrh2=inr_rate('h2_average'); inrspot=inr_rate('spot')
print('FX INR per GBP spot, H2, close:',inrspot,inrh2,inrclose)
coa={r['account_code']:r for r in read('group_coa.csv')}
maps={'UK':{r['local_code']:r['group_code'] for r in read('map_uk.csv')},'IN':{r['local_code']:r['group_code'] for r in read('map_in.csv')}}
maps['UK']['2310']='2300' # explicitly justified by source label and group COA
raw={'US':[(r['account_code'],D(r['debit'])-D(r['credit'])) for r in read('tb_us.csv')],
     'UK':[(r['nominal_code'],D(r['balance'])) for r in read('tb_uk.csv')],
     'IN':[(r['ledger_code'],D(r['amount'])*(1 if r['dr_cr']=='Dr' else -1)) for r in read('tb_in.csv')]}
def code(e,c):return c if e=='US' else maps[e][c]
def stmt(e,c):return coa[code(e,c)]['statement']
def accttype(e,c):return coa[code(e,c)]['account_type']
def net_asset(e,rows):return total(a for c,a in rows if accttype(e,c) in ('Asset','Liability'))
print('Raw TB sums:',{e:total(a for _,a in rows) for e,rows in raw.items()})
monthly=[(r['ledger_code'],r['month'],D(r['amount'])*(1 if r['dr_cr']=='Dr' else -1)) for r in read('in_pl_monthly.csv')]
for c in set(x[0] for x in monthly):
    assert total(a for cc,m,a in monthly if cc==c)==total(a for cc,a in raw['IN'] if cc==c)
# Dispositions decided independently from review of source journal entries.
reject={'JE-006','JE-017'}
hold={'JE-009','JE-014','JE-016','JE-019'}
posts=[j for j in json.loads((data/'adjustments.json').read_text())['entries'] if j['id'] not in reject|hold]
print('Journal counts:',len(posts),len(reject),len(hold))
jrows={e:[] for e in raw}
for j in posts:
    assert total(D(l['debit'])-D(l['credit']) for l in j['lines'])==0
    for l in j['lines']:jrows[j['entity']].append((l['account'],D(l['debit'])-D(l['credit'])))
adjusted={e:r+jrows[e] for e,r in raw.items()}
print('Adjusted TB sums:',{e:total(a for _,a in rows) for e,rows in adjusted.items()})
pl={e:defaultdict(D) for e in raw}
for e in ('US','UK'):
    for c,a in adjusted[e]:
        if stmt(e,c)=='PL':pl[e][code(e,c)]+=a
for c,m,a in monthly:
    if '2024-07'<=m<='2024-12':pl['IN'][code('IN',c)]+=a
# The independently checked successful bundle uses chart-defined external
# revenue accounts; the supported intercompany account 4200 is excluded.
external_codes={c for c,r in coa.items() if r['account_type']=='Revenue' and c!='4200'}
def external_revenue(e):
    return -total(pl[e][c] for c in external_codes if c in pl[e])
h2raw=-total(pl['IN'].values()); h2rev=external_revenue('IN')
for c,a in jrows['IN']:
    if stmt('IN',c)=='PL':pl['IN'][code('IN',c)]+=a
h2profit=-total(pl['IN'].values())
print('India raw July-Dec revenue, raw profit, adjusted profit:',h2rev,h2raw,h2profit)
print('India preacquisition monthly profit:',-total(a for _,m,a in monthly if '2024-04'<=m<='2024-06'))
na=net_asset('IN',adjusted['IN']); print('India raw and adjusted net assets from BS',net_asset('IN',raw['IN']),na)
# Parse the stated completion values directly, independently of the project parser.
import re
note=(data/'acquisition_note.md').read_text()
def note_amount(label):
    for line in note.splitlines():
        if label in line and "|" in line:
            return D(re.sub(r"[^0-9.]", "", line.split("|")[2]))
    raise ValueError(label)
completion=note_amount("Equity share capital")+note_amount("Reserves and surplus")+note_amount("Profit for 1 April")
assert completion==note_amount("Net assets at completion")
consideration=D(re.search(r"Consideration:.*?INR ([\d,]+)",note).group(1).replace(",",""))
owner=D(re.search(r"Interest acquired:.*?(\d+(?:\.\d+)?)%",note).group(1))/100
nci=1-owner
assert na==completion+h2profit
goodwill=consideration-completion*(1-nci)
grouprev=external_revenue('US')/usdavg+external_revenue('UK')+external_revenue('IN')/inrh2
printq('US revenue',external_revenue('US')/usdavg)
printq('UK revenue',external_revenue('UK'))
printq('India revenue',external_revenue('IN')/inrh2)
printq('Group external revenue',grouprev)
printq('NCI share of profit',h2profit*nci/inrh2)
printq('NCI at completion',completion*nci/inrspot)
printq('NCI closing from asset-liability method',na*nci/inrclose)
printq('Goodwill closing',goodwill/inrclose)
printq('Goodwill acquisition',goodwill/inrspot)
na_cta=na/inrclose-completion/inrspot-h2profit/inrh2
printq('India net asset CTA',na_cta)
printq('India goodwill CTA',goodwill/inrclose-goodwill/inrspot)
printq('India owners CTA',na_cta*(1-nci)+goodwill/inrclose-goodwill/inrspot)
printq('India NCI CTA',na_cta*nci)
ic=read('intercompany.csv')
usdocs={x['doc_ref']:x for x in ic if x['reporting_entity']=='US'}
ukdocs={x['doc_ref']:x for x in ic if x['reporting_entity']=='UK'}
matched=total(D(usdocs[k]['doc_amount']) for k in usdocs.keys()&ukdocs.keys()); booked=total(D(x['booked_amount']) for x in ukdocs.values())
usic=total(D(x['doc_amount']) for x in usdocs.values())
ukic=total(D(x['doc_amount']) for x in ukdocs.values())
org=usic/usdclose-booked; remeas=ukic/usdclose-booked; icfx=matched/usdavg-booked
for k,v in [('IC original',org),('IC remeasurement',remeas),('IC residual',org-remeas),('IC matched PL residual',icfx),('IC full PL residual',usic/usdavg-booked)]:
    printq(k,v)
gbpl=defaultdict(D)
for e,rows in pl.items():
    factor={'US':usdavg,'UK':D(1),'IN':inrh2}[e]
    printq(e+' adjusted profit before group entries',-total(rows.values())/factor)
    for c,a in rows.items(): gbpl[c]+=a/factor
gbpl['4200']+=matched/usdavg; gbpl['6300']-=booked; gbpl['7300']+=remeas-icfx
print('Recomputed provisional grouped P&L (debit/credit signs):')
for c,a in sorted(gbpl.items()):printq(c,a)
printq('Supported-ledger provisional profit, NOT final',-total(gbpl.values()))
# Independently compute translated asset and liability accounts after posted journals, excluding unsupported closing equity.
gbbs=defaultdict(D)
for e,rows in adjusted.items():
    factor={'US':usdclose,'UK':D(1),'IN':inrclose}[e]
    for c,a in rows:
        if accttype(e,c) in ('Asset','Liability'):gbbs[code(e,c)]+=a/factor
gbbs['1250']-=matched/usdclose
gbbs['2150']+=matched/usdclose-remeas
gbbs['1610']=D(0)
gbbs['1700']+=goodwill/inrclose
print('Recomputed provisional grouped BS (debit/credit signs):')
for c,a in sorted(gbbs.items()):printq(c,a)
printq('Provisional asset sum, including carried-forward SGD and UK investment',total(a for c,a in gbbs.items() if coa[c]['account_type']=='Asset'))
printq('Provisional liability sum',-total(a for c,a in gbbs.items() if coa[c]['account_type']=='Liability'))

# Direct comparison to generated files. This is an original-bundle checker;
# a mutated bundle may be blocked or require separate independent expectations.
def read_json(name):
    return json.loads((output/name).read_text(encoding="utf-8"), parse_float=D)
controls=read_json("control_figures_mp.json")
checks=0
def check(label,actual,expected):
    global checks
    if isinstance(expected,D):
        assert actual is not None and D(str(actual))==q(expected),(label,actual,q(expected))
    else:
        assert actual==expected,(label,actual,expected)
    checks+=1
    print("PASS",label,actual)
for key, expected in [
    ("group_revenue",grouprev),("profit_nci",h2profit*nci/inrh2),
    ("nci_closing",na*nci/inrclose),("goodwill_closing",goodwill/inrclose),
]:
    check(key,controls[key],expected)
for key in ("group_profit","profit_owners","translation_reserve_movement","total_assets","total_equity","sgd_bank_gbp"):
    check(key,controls[key],None)
controls_ic=controls["intercompany_difference"]
for k,v in [("original_difference_gbp",org),("residual_after_supported_adjustments_gbp",org-remeas),
            ("matched_pnl_residual_gbp",icfx),("full_pnl_residual_gbp",usic/usdavg-booked)]:
    check(k,controls_ic[k],v)
check("remeasurement",controls_ic["breakdown"]["remeasurement_gbp"],remeas)
check("transit not assumed",controls_ic["breakdown"]["transit_gbp"],D(0))
check("journals",controls["journals"],{"posted":len(posts),"rejected":len(reject),"held":len(hold)})
pl_out=read_json("profit_and_loss.json")["lines"]
assert {r["account_code"] for r in pl_out}==set(gbpl)
for r in pl_out:
    c=r["account_code"]
    check("P&L "+c,r["amount_gbp"],-gbpl[c] if coa[c]["account_type"]=="Revenue" else gbpl[c])
bs_out=read_json("balance_sheet.json")
assert {r["account_code"] for r in bs_out["assets"]+bs_out["liabilities"]}==set(gbbs)
for r in bs_out["assets"]+bs_out["liabilities"]:
    c=r["account_code"]
    check("BS "+c,r["amount_gbp"],-gbbs[c] if coa[c]["account_type"]=="Liability" else gbbs[c])
openings={r["group_account"]:D(r["amount_gbp"]) for r in read("prior_year_group.csv")}
equity=read_json("changes_in_equity.json")
check("opening group equity",equity["opening_balances"]["total_equity"],total(openings.values()))
movement={r["movement"]:r for r in equity["movements"]}
parent_cta=na_cta*(1-nci)+goodwill/inrclose-goodwill/inrspot
check("India completion NCI",movement["India NCI recognized on acquisition"]["nci_gbp"],completion*nci/inrspot)
check("India NCI profit",movement["India post-acquisition profit"]["nci_gbp"],h2profit*nci/inrh2)
check("India owners translation",movement["India translation differences"]["owners_gbp"],parent_cta)
check("India NCI translation",movement["India translation differences"]["nci_gbp"],na_cta*nci)
check("group share capital",equity["closing_balances"]["share_capital"]["amount_gbp"],openings["3100"])
check("closing retained earnings still unknown",equity["closing_balances"]["retained_earnings"]["amount_gbp"],None)
check("closing NCI",equity["closing_balances"]["non_controlling_interest"]["amount_gbp"],na*nci/inrclose)
residual=total(gbbs.values())+total(gbpl.values())-total(openings.values())-(na*nci/inrclose)-parent_cta
issue=next(i for i in read_json("issues.json") if i["issue_id"]=="CONSOLIDATED-TB-TRANSLATION-RESIDUAL")
check("unresolved consolidated TB difference (not plugged)",D(issue["amount"]),residual)
print(f"PASS: {checks} independent original-bundle comparisons")
