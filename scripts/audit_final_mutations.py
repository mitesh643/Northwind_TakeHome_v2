"""Reproduce the final audit on isolated copies, without modifying original inputs or output."""
import csv, json, subprocess, shutil, sys, tempfile
from pathlib import Path
from decimal import Decimal
repo=Path(sys.argv[1] if len(sys.argv)>1 else '.').resolve()
assert (repo/'data/entities.csv').is_file(), 'Pass the Northwind project folder'
base=Path(tempfile.mkdtemp(prefix='northwind_readonly_audit_')).resolve()
print('Audit copies and logs:',base)
def mutate_csv(d,filename,fn):
 p=d/filename
 with p.open(newline='') as f:
  reader=csv.DictReader(f); fields=reader.fieldnames; rows=list(reader)
 fn(rows)
 with p.open('w',newline='') as f:
  w=csv.DictWriter(f,fields); w.writeheader();w.writerows(rows)
def update(rows,pred,**kwargs):
 for r in rows:
  if pred(r):r.update(kwargs)
def edit_journal(d,ident,fn):
 p=d/'adjustments.json';j=json.loads(p.read_text());fn(next(e for e in j['entries'] if e['id']==ident));p.write_text(json.dumps(j))
def run(name,edit):
 path=base/name
 path.mkdir();d=path/'data';shutil.copytree(repo/'data',d)
 o=path/'output'
 # Start from valid old reports, mimicking a rerun.
 shutil.copytree(repo/'output',o)
 edit(d)
 p=subprocess.run([sys.executable,'-m','nwg_consolidation.pipeline','--phase','phase3','--data',str(d),'--output',str(o)],cwd=repo,capture_output=True,text=True)
 (path/'run.log').write_text(p.stdout+p.stderr)
 print('\n',name,'exit',p.returncode,'outputs',len([p for p in o.iterdir() if p.is_file()]))
 print(' | '.join([l for l in (p.stdout+p.stderr).splitlines() if l.startswith(('Validation checks','BLOCKED:','KeyError:','decimal.InvalidOperation:','StopIteration','TypeError:','WARN uk_','Journal dispositions'))]))
 if (o/'control_figures_mp.json').exists():
  c=json.loads((o/'control_figures_mp.json').read_text());print('controls', {k:c[k] for k in ('group_revenue','profit_nci','nci_closing','goodwill_closing','sgd_bank_gbp','journals')})
 if (o/'changes_in_equity.json').exists():
  c=json.loads((o/'changes_in_equity.json').read_text());print('opening',c['opening_balances'])
 if (o/'issues.json').exists():
  issues=json.loads((o/'issues.json').read_text());print('focus issues',[(i['classification'],i['message'][:140]) for i in issues if i['system_action']=='blocked' or 'JE-009' in i['message'] or 'rate' in i['classification'] or 'UK-HISTORY' in i['issue_id'] or 'subledger_control' in i['classification']])
 if (o/'consolidated_tb.csv').exists():
  with (o/'consolidated_tb.csv').open(newline='') as f:r=list(csv.DictReader(f))
  if name=='wrong_rate_date': print('US cash',[(x['gbp_amount'],x['rate']) for x in r if x['entity_id']=='US' and x['local_account_code']=='1100'])
  if name=='new_usd_bank': print('UK bank',[(x['local_account_code'],x['gbp_amount'],x['rate_type']) for x in r if x['entity_id']=='UK' and x['group_account']=='1100'])
  if name=='new_asset_code': print('1750 TB',[(x['gbp_amount'],x['source_file']) for x in r if x['group_account']=='1750'],'BS includes?',any(x['account_code']=='1750' for x in json.loads((o/'balance_sheet.json').read_text())['assets']))
  if name=='bad_reversal': print('JE009 posted',[(x['group_account'],x['gbp_amount']) for x in r if x['source_record_id']=='JE-009'])
run('wrong_rate_date',lambda d:mutate_csv(d,'fx_rates.csv',lambda r:update(r,lambda x:x['base_currency']=='GBP' and x['quote_currency']=='USD' and x['rate_type']=='closing',as_of='2023-12-31')))
run('uk_ownership_75',lambda d:mutate_csv(d,'entities.csv',lambda r:update(r,lambda x:x['entity_id']=='UK',ownership_pct='75')))
run('uk_acquired_in_october',lambda d:mutate_csv(d,'entities.csv',lambda r:update(r,lambda x:x['entity_id']=='UK',acquisition_date='2024-10-01')))
run('uk_acquisition_date_missing',lambda d:mutate_csv(d,'entities.csv',lambda r:update(r,lambda x:x['entity_id']=='UK',acquisition_date='')))
run('opening_re_missing',lambda d:mutate_csv(d,'prior_year_group.csv',lambda r:r.__setitem__(slice(None),[x for x in r if x['group_account']!='3200'])))
run('opening_nci_missing',lambda d:mutate_csv(d,'prior_year_group.csv',lambda r:r.__setitem__(slice(None),[x for x in r if x['group_account']!='3400'])))
run('opening_stale_date',lambda d:mutate_csv(d,'prior_year_group.csv',lambda r:update(r,lambda x:x['group_account']=='3100',as_of='2022-12-31')))
run('bad_reversal',lambda d:edit_journal(d,'JE-009',lambda e:e.update(description='Reverse Q3 consultancy accrual JE-006')))
run('missing_sgd_amount',lambda d:mutate_csv(d,'tb_uk.csv',lambda r:update(r,lambda x:x['nominal_code']=='1210',txn_amount='')))
# Add a supplied USD foreign currency amount to the existing UK bank, GBP carrying amount unchanged.
run('new_usd_bank',lambda d:mutate_csv(d,'tb_uk.csv',lambda r:update(r,lambda x:x['nominal_code']=='1200',description='Bank - Barclays USD',txn_currency='USD',txn_amount='1500000.00')))
def new_asset(d):
 mutate_csv(d,'group_coa.csv',lambda r:r.append(dict(account_code='1750',account_name='Other non-current assets',account_type='Asset',statement='BS',cash_flow_category='Investing',normal_balance='Debit')))
 mutate_csv(d,'tb_us.csv',lambda r:update(r,lambda x:x['account_code']=='1400',account_code='1750',account_name='Other non-current assets'))
 # Clear related journal on old prepayment account? no, it remains mapped, financial statements must contain new row.
run('new_asset_code',new_asset)
run('malformed_journal',lambda d:edit_journal(d,'JE-001',lambda e:e['lines'][0].pop('credit')))

run('wrong_uk_currency',lambda d:mutate_csv(d,'entities.csv',lambda r:update(r,lambda x:x['entity_id']=='UK',functional_currency='USD')))
run('missing_uk_controls',lambda d:mutate_csv(d,'subledger_controls.csv',lambda r:r.__setitem__(slice(None),[x for x in r if x['entity_id']!='UK'])))
run('stale_uk_control',lambda d:mutate_csv(d,'subledger_controls.csv',lambda r:update(r,lambda x:x['entity_id']=='UK' and x['ledger']=='Accounts receivable (trade)',control_total='1985000.00',as_of='2023-12-31')))
for name in ('uk_acquisition_date_missing','opening_re_missing','missing_sgd_amount','malformed_journal'):
 path=base/name
 p=subprocess.run([sys.executable,'-m','nwg_consolidation.pipeline','--phase','phase3','--data',str(path/'data'),'--output',str(path/'fresh')],cwd=repo,capture_output=True,text=True)
 (path/'fresh.log').write_text(p.stdout+p.stderr)
 print(name,'fresh exit',p.returncode,'files',sorted(x.name for x in (path/'fresh').glob('*') if x.is_file()),'last line',(p.stdout+p.stderr).splitlines()[-1])
