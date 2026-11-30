import {test,expect} from '@playwright/test';
import {readFile} from 'node:fs/promises';

test('exports a real workspace result for the CLI without credentials',async({page},info)=>{
  test.skip(process.env.VIVACITY_RUN_REAL_WORKSPACE!=='1','Enable real physics jobs explicitly.');
  await page.route('**/v1/sessions',async route=>{
    if(route.request().method()!=='POST')return route.continue();
    await route.continue({postData:{...route.request().postDataJSON(),realtime_execution:false}});
  });
  await page.goto('/workspace');
  const start=page.getByRole('button',{name:'Start experiments'});
  await expect(start).toBeEnabled();
  await start.click();
  await expect(page.getByTestId('experiment-status')).toHaveText(/^(PASS|FAIL)$/,{timeout:260000});
  const capabilities=await page.evaluate(()=>Object.keys(localStorage)
    .filter(key=>key.startsWith('vivacity:cli:session:')||key==='vivacity:workspace-capability')
    .map(key=>localStorage.getItem(key)).filter((value):value is string=>Boolean(value)));
  expect(capabilities.length).toBeGreaterThan(0);
  await page.getByRole('link',{name:'Records',exact:true}).click();
  const download=page.waitForEvent('download',{timeout:120000});
  await page.getByRole('button',{name:'Export CLI history'}).click();
  const path=info.outputPath('vivacity-cli-history.json');
  await (await download).saveAs(path);
  const raw=await readFile(path,'utf8');
  const archive=JSON.parse(raw);
  expect(archive.schema_version).toBe('vivacity.cli-history/1.0');
  expect(archive.records.some((row:{kind:string;measurements:{simulation_steps?:number}})=>
    row.kind==='workspace'&&(row.measurements.simulation_steps??0)>0)).toBe(true);
  for(const token of capabilities)expect(raw).not.toContain(token);
});
