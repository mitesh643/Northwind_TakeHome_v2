"""Northwind take-home independent audit harness.
Usage: python scripts/audit_mutations.py /path/to/Northwind_TakeHome_v2
Standard library only. All mutations are applied to separate copies of the data.
Each case runs the actual Phase 3 CLI, preserves its exit code, log, and reports.
The independent arithmetic section is for the supplied original NWG-D0BC data.
Expected values from new/other bundles may differ; journal judgments are explicit.
This is an audit harness, not a proposed fix to the application.
"""
import csv,json,shutil,subprocess,sys,tempfile,hashlib,os
from pathlib import Path
from decimal import Decimal as D
if len(sys.argv) != 2:
    raise SystemExit("Usage: python scripts/audit_mutations.py PATH_TO_REPOSITORY")
repo=Path(sys.argv[1]).resolve()
if not (repo/'data'/'tb_us.csv').exists() or not (repo/'nwg_consolidation'/'pipeline.py').exists():
    raise SystemExit("Repository must contain data/ and nwg_consolidation/pipeline.py")
base=Path(tempfile.mkdtemp(prefix='northwind_audit_',dir=Path.cwd()))
print("Audit data copies, reports, and logs:",base)
def data_hashes():
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (repo/'data').iterdir() if p.is_file()}
original_hashes=data_hashes()
def edit(p,fn):
    with p.open(newline='') as f:
        r=csv.DictReader(f); fields=r.fieldnames; rows=list(r)
    rows=fn(rows)
    with p.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
def change(p,old,new):
    s=p.read_text(); assert old in s; p.write_text(s.replace(old,new,1))
def journal(p,fn):
    a=json.loads(p.read_text()); fn(a['entries']); p.write_text(json.dumps(a,indent=2))
def test(name, mutate):
    c=base/name
    shutil.copytree(repo/'data',c/'data')
    d=c/'data'; o=c/'output'
    mutate(d)
    process=subprocess.run([sys.executable,'-m','nwg_consolidation.pipeline','--phase','phase3','--data',str(d),'--output',str(o)],cwd=repo,capture_output=True,text=True)
    (c/'log.txt').write_text(process.stdout+process.stderr)
    print('\n===',name,'exit=',process.returncode, 'outputs=',len(list(o.glob('*.*'))))
    for line in (process.stdout+process.stderr).splitlines():
        if line.startswith(('Validation checks:','FAILED','BLOCKED:','ValueError:','KeyError:','StopIteration','ISSUE')) and (not line.startswith('ISSUE') or any(k in line for k in ('MISSING','missing_counterparty','unmapped_trial','duplicate_monthly','RATE','indeterminate_control_figure','INVALID','mismatch','INDIA-INVESTMENT'))):
            if any(k in line for k in ('CONTROL-GROUP_PROFIT','CONTROL-PROFIT_OWNERS','CONTROL-TRANSLATION','CONTROL-TOTAL_EQUITY','subledger_control_mismatch')): continue
            print(line)
    if (o/'issues.json').exists() and not (o/'control_figures_mp.json').exists():
        for issue in json.loads((o/'issues.json').read_text()):
            if issue["system_action"] == "blocked" and not issue.get("journal_disposition"):
                print("BLOCKED EVIDENCE:", issue["classification"], issue["source"], issue["amount"], issue["currency"], issue["message"])
    if (o/'control_figures_mp.json').exists():
        f=json.loads((o/'control_figures_mp.json').read_text())
        print('controls:',f)
        pnl=json.loads((o/'profit_and_loss.json').read_text())['lines']
        bs=json.loads((o/'balance_sheet.json').read_text())
        print('selected:',{x['account_code']:x['amount_gbp'] for x in pnl+bs['assets']+bs['liabilities']+bs['equity'] if x['account_code'] in ('1100','1250','2150','3100','4100','4200','6300','7300')})
        print('net rounded TB:',sum(D(row['gbp_amount']) for row in csv.DictReader((o/'consolidated_tb.csv').open())))
        if (o/'issues.json').exists():
            issues=json.loads((o/'issues.json').read_text())
            if name=='invalid_journal_negative':
                print('JE-001 issue records:',[x for x in issues if '#JE-001' in x['source']])
    return process.returncode,o
def append_sgd(d):
    with (d/'fx_rates.csv').open('a') as f:f.write('GBP,SGD,closing,2.0000,2024-12-31,SGD per 1 GBP\n')
def sale(d):
    change(d/'tb_us.csv','18400000.00','18527800.00')
    change(d/'tb_us.csv','4875000.00','5002800.00')
def missing_map(d):
    edit(d/'map_uk.csv',lambda r:[x for x in r if x['local_code']!='4000'])
def complete_ic(d):
    # receiving-side book 10,160 USD at 8,000 GBP and reflect same in UK TB; matches source invoice and balanced.
    with (d/'intercompany.csv').open('a') as f:f.write('UK,US,INV-US-2291,2024-12-31,USD,10160.00,GBP,8000.00,Management fee\n')
    change(d/'tb_uk.csv','-629840.00,-490707.72','-640000.00,-498707.72')
    change(d/'tb_uk.csv','490707.72\n7500','498707.72\n7500')
def wrong_counterparty(d):
    change(d/'intercompany.csv','UK,US,INV-US-2201','UK,IN,INV-US-2201')
def wrong_uk_booked(d):
    change(d/'intercompany.csv','124770.21','174770.21')
def remove_h2(d):
    edit(d/'fx_rates.csv',lambda r:[x for x in r if not (x['base_currency']=='USD' and x['quote_currency']=='INR' and x['rate_type']=='h2_average')])
def ownership(d):
    change(d/'entities.csv','INR,80,2024-07-01','INR,70,2024-07-01')
def alter_period(d):
    change(d/'entities.csv','INR,80,2024-07-01','INR,80,2024-10-01')
def monthly_duplicate(d):
    # Same total, but December is now a duplicated June row; should fail completeness check
    change(d/'in_pl_monthly.csv','IN-REV,Revenue from operations,2024-12','IN-REV,Revenue from operations,2024-06')
def invalid_journal(d):
    def mutate(entries):
        e=next(x for x in entries if x['id']=='JE-001')
        e['lines'][0]['debit']='-85000.00'; e['lines'][1]['credit']='-85000.00'
    journal(d/'adjustments.json',mutate)
def cap_movement(d):
    def mutate(entries):
        entries.append(dict(id='JE-AUDIT-CAP',entity='US',date='2024-12-31',description='Issue shares for cash; historical amount at issue',prepared_by='audit',lines=[{'account':'1100','debit':'125300.00','credit':'0.00'},{'account':'3100','debit':'0.00','credit':'125300.00'}]))
    journal(d/'adjustments.json',mutate)
def fx_change(d):
    change(d/'fx_rates.csv','GBP,USD,closing,1.2530','GBP,USD,closing,1.3000')
def journal_change(d):
    def mutate(e):
        j=next(x for x in e if x['id']=='JE-012')
        j['lines'][0]['debit']='2850000.00'; j['lines'][1]['credit']='2850000.00'
    journal(d/'adjustments.json',mutate)
def balanced_india_sales(d):
    change(d/'in_pl_monthly.csv','2024-12,78660000','2024-12,79660000')
    change(d/'tb_in.csv','642000000.00','643000000.00')
    change(d/'tb_in.csv','285000000.00','286000000.00')
def changed_pre_journal(d):
    journal(d/'adjustments.json',lambda entries:next(x for x in entries if x['id']=='JE-012').update(date='2024-06-30'))
def wrong_valid_mapping(d):
    change(d/'map_uk.csv','4000,Sales,4100','4000,Sales,6500')
def valid_spot_precision(d):
    change(d/'fx_rates.csv','GBP,USD,spot,1.2645','GBP,USD,spot,1.2646')
def invalid_tb(d):
    change(d/'tb_us.csv','4875000.00','4875001.00')
def independent_recalc(data):
    import csv,json,sys
    from collections import defaultdict
    from decimal import Decimal as D, ROUND_HALF_UP
    from pathlib import Path
    data=Path(data)
    def read(name):
        with (data/name).open(newline='') as f: return list(csv.DictReader(f))
    def total(a):return sum(a,D(0))
    def q(a):return a.quantize(D('.01'), rounding=ROUND_HALF_UP)
    def printq(key,val):print(f'{key}: {q(val)}')
    rates={(r['base_currency'],r['quote_currency'],r['rate_type']):D(r['rate']) for r in read('fx_rates.csv')}
    usdavg=rates['GBP','USD','average']; usdclose=rates['GBP','USD','closing']
    inrclose=usdclose*rates['USD','INR','closing']; inrh2=rates['GBP','USD','h2_average']*rates['USD','INR','h2_average']; inrspot=rates['GBP','USD','spot']*rates['USD','INR','spot']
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
    h2raw=-total(pl['IN'].values()); h2rev=-pl['IN']['4100']
    for c,a in jrows['IN']:
        if stmt('IN',c)=='PL':pl['IN'][code('IN',c)]+=a
    h2profit=-total(pl['IN'].values())
    print('India raw July-Dec revenue, raw profit, adjusted profit:',h2rev,h2raw,h2profit)
    print('India preacquisition monthly profit:',-total(a for _,m,a in monthly if '2024-04'<=m<='2024-06'))
    na=net_asset('IN',adjusted['IN']); print('India raw and adjusted net assets from BS',net_asset('IN',raw['IN']),na)
    completion=D('250000000')+D('410000000')+D('18000000'); consideration=D('690000000'); nci=D('.2')
    assert na==completion+h2profit
    goodwill=consideration-completion*(1-nci)
    grouprev=-pl['US']['4100']/usdavg-pl['UK']['4100']-pl['IN']['4100']/inrh2
    printq('US revenue',-pl['US']['4100']/usdavg)
    printq('UK revenue',-pl['UK']['4100'])
    printq('India revenue',-pl['IN']['4100']/inrh2)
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

print("=== Original independent calculation ===")
independent_recalc(repo/'data')
baseline_code, baseline_output = test('baseline',lambda d:None)
print("Archived outputs match after normalizing line endings:")
for f in sorted((repo/'output').glob('*.*')):
    other=baseline_output/f.name
    print(f.name, other.exists() and f.read_bytes().replace(b'\r\n',b'\n')==other.read_bytes().replace(b'\r\n',b'\n'))
for name,fn in [
 ('sgd_closing_added',append_sgd),('balanced_us_sale',sale),('missing_uk_sales_mapping',missing_map),('wrong_valid_mapping',wrong_valid_mapping),('full_matched_ic',complete_ic),('wrong_ic_counterparty',wrong_counterparty),('wrong_uk_booked',wrong_uk_booked),('missing_inr_h2_rate',remove_h2),('conflicting_ownership',ownership),('conflicting_acq_date',alter_period),('monthly_missing_december_duplicate_june',monthly_duplicate),('invalid_journal_negative',invalid_journal),('parent_share_issue',cap_movement),('valid_fx_change',fx_change),('valid_spot_precision',valid_spot_precision),('valid_india_journal_change',journal_change),('balanced_india_sales',balanced_india_sales),('pre_acquisition_journal',changed_pre_journal),('unbalanced_tb',invalid_tb)]:
    test(name,fn)

assert data_hashes()==original_hashes, "Original data files changed!"
print("\nOriginal source-data SHA-256 hashes unchanged.")
