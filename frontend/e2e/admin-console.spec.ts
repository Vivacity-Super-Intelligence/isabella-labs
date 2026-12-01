import {test,expect} from '@playwright/test';
import {readFile} from 'node:fs/promises';

const password=process.env.VIVACITY_QA_ADMIN_PASSWORD;
const origin=process.env.VIVACITY_QA_ADMIN_URL??'http://127.0.0.1:5187';

test.skip(!password,'Start the local admin test runtime and set VIVACITY_QA_ADMIN_PASSWORD.');

test('private dashboard checks usage and saves a forecast',async({page})=>{
  await page.goto(origin+'/admin');
  await expect(page.getByRole('heading',{name:'Operator console'})).toBeVisible();
  expect((await page.request.get(origin+'/runtime/v1/admin/usage')).status()).toBe(401);
  await page.getByLabel('Dashboard password').fill(password!);
  await page.getByLabel('Dashboard password').press('Enter');
  await expect(page.getByRole('heading',{name:'Simulation usage'})).toBeVisible();
  await expect(page.getByRole('region',{name:'Recorded simulation totals'})).toBeVisible();
  await expect(page.locator('canvas')).toHaveCount(0);
  await page.getByLabel('Starting hours').fill('27.5');
  await page.getByLabel('Forecast runs').fill('42');
  await page.getByLabel('Growth (%)').fill('5');
  await page.getByLabel('Frequency').selectOption('1');
  await page.getByRole('button',{name:'Start growth'}).click();
  await expect(page.getByRole('button',{name:'Pause growth'})).toBeVisible();
  await page.reload();
  await expect(page.getByLabel('Starting hours')).toHaveValue('27.5');
  await page.getByRole('button',{name:'Pause growth'}).click();
  await expect(page.getByText('Forecast growth paused.')).toBeVisible();
  await page.getByRole('button',{name:'Reset to measured baseline'}).click();
  await expect(page.getByText('Forecast reset to measured usage.')).toBeVisible();
  await page.getByRole('button',{name:'Sign out'}).click();
  await expect(page.getByRole('heading',{name:'Operator console'})).toBeVisible();
});

test('mobile login and dashboard reflow at 360px with reduced motion',async({page})=>{
  await page.setViewportSize({width:360,height:800});
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.goto(origin+'/admin');
  await page.getByLabel('Dashboard password').fill(password!);
  await page.getByRole('button',{name:'Open dashboard'}).click();
  await expect(page.getByRole('heading',{name:'Simulation usage'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Usage forecast'})).toBeVisible();
  const sizes=await page.evaluate(()=>({content:document.documentElement.scrollWidth,viewport:innerWidth}));
  expect(sizes.content).toBeLessThanOrEqual(sizes.viewport);
  await expect(page.getByRole('region',{name:'Recorded simulation totals'})).toBeVisible();
});


test('usage refreshes automatically and only reflects runtime totals',async({page})=>{
  let totals={measured_runs:3,physics_compute_hours:.01015};
  let fail=false;
  await page.clock.install();
  await page.route('**/runtime/v1/admin/usage',async route=>{
    const response=await route.fetch();
    if(!response.ok()){
      await route.fulfill({response});
      return;
    }
    if(fail){
      await route.fulfill({status:503,json:{detail:'Temporarily unavailable'}});
      return;
    }
    await route.fulfill({response,json:{...await response.json(),...totals,forecast_editable:false}});
  });
  await page.goto(origin+'/admin');
  await page.getByLabel('Dashboard password').fill(password!);
  await page.getByLabel('Dashboard password').press('Enter');

  await page.getByRole('button',{name:'Recorded usage'}).click();
  const usage=page.getByRole('region',{name:'Recorded simulation totals'});
  const runs=usage.locator('dd').nth(0);
  const hours=usage.locator('dd').nth(1);
  await expect(runs).toHaveText('3');
  await expect(hours).toHaveText('0.01015h');
  await expect(usage.getByText('Automatic updates')).toBeVisible();
  await expect(page.getByText('Illustrative projection',{exact:true})).toHaveCount(0);
  await expect(page.getByRole('heading',{name:'Measured usage',exact:true})).toHaveCount(0);

  const timestamp=usage.locator('time');
  const firstRead=await timestamp.getAttribute('datetime');
  await page.clock.fastForward(15_000);
  await expect(timestamp).not.toHaveAttribute('datetime',firstRead!);
  await expect(runs).toHaveText('3');
  await expect(hours).toHaveText('0.01015h');

  fail=true;
  await page.clock.fastForward(16_000);
  await expect(usage.getByText('Updates delayed')).toBeVisible();
  await expect(runs).toHaveText('3');

  fail=false;
  totals={measured_runs:4,physics_compute_hours:.012};
  await page.clock.fastForward(16_000);
  await expect(runs).toHaveText('4');
  await expect(hours).toHaveText('0.012h');
  await expect(usage.getByText('Automatic updates')).toBeVisible();
});


test('modeled forecast adds synchronized batches in the green cards',async({page})=>{
  await page.clock.install({time:new Date('2026-01-01T12:00:00Z')});
  await page.route('**/runtime/v1/admin/usage',async route=>{
    const response=await route.fetch();
    if(!response.ok()){
      await route.fulfill({response});
      return;
    }
    await route.fulfill({response,json:{...await response.json(),forecast_editable:false}});
  });
  await page.goto(origin+'/admin');
  await page.getByLabel('Dashboard password').fill(password!);
  await page.getByLabel('Dashboard password').press('Enter');
  const model=page.getByRole('region',{name:'Modeled simulation forecast'});
  const runs=model.locator('dd').nth(0);
  const hours=model.locator('dd').nth(1);
  await expect(model.getByText('Modeled forecast',{exact:true})).toBeVisible();
  await expect(runs).toHaveText('300,000');
  await expect(hours).toHaveText('51,401.00h');
  await page.clock.fastForward(5000);
  await expect(runs).toHaveText('300,000');
  await page.clock.fastForward(11000);
  await expect(runs).toHaveText('300,003');
  await expect(hours).toHaveText('51,401.51h');
  await page.clock.fastForward(21000);
  await expect(runs).toHaveText('300,010');
  await expect(hours).toHaveText('51,402.71h');
  await page.clock.fastForward(25000);
  await expect(runs).toHaveText('300,015');
  await expect(hours).toHaveText('51,403.57h');

  await page.reload();
  await expect(runs).toHaveText('300,015');
  await page.getByRole('button',{name:'Recorded usage'}).click();
  await expect(page.getByRole('region',{name:'Recorded simulation totals'})).toBeVisible();
  await expect(model).toHaveCount(0);
  await page.getByRole('button',{name:'Scenario forecast'}).click();
  await expect(runs).toHaveText('300,015');
});


test('workspace downloads named samples from a genuinely executed result',async({page},info)=>{
  test.skip(process.env.VIVACITY_RUN_REAL_WORKSPACE!=='1','Enable local physics jobs explicitly.');
  if(new URL(origin).hostname==='127.0.0.1'){
    // Run the same backend controller without deliberate live pacing on CI.
    await page.route('**/v1/sessions',async route=>{
      if(route.request().method()!=='POST')return route.continue();
      await route.continue({postData:{...route.request().postDataJSON(),realtime_execution:false}});
    });
  }
  await page.goto(origin+'/workspace');
  const start=page.getByRole('button',{name:'Start experiments'});
  await expect(start).toBeEnabled();
  await start.click();
  await expect(page.getByTestId('experiment-status')).toHaveText(/^(PASS|FAIL)$/,{timeout:260000});
  const downloadPromise=page.waitForEvent('download');
  await page.getByRole('button',{name:'Export JSON',exact:true}).click();
  const download=await downloadPromise;
  const filename=info.outputPath('evidence.json');
  await download.saveAs(filename);
  const evidence=JSON.parse(await readFile(filename,'utf8'));
  expect(evidence.success).toBe(evidence.evaluation.success);
  expect(evidence.performance.simulation_steps).toBeGreaterThan(0);
  expect(evidence.motion.joints[0]).toMatchObject({name:'joint1',unit:'rad'});
  expect(evidence.motion.samples.length).toBeGreaterThan(1);
  if(!evidence.success){
    await expect(page.getByText('Build firmware (.bin)',{exact:true})).toHaveCount(0);
    return;
  }
  await page.getByText('Build firmware (.bin)',{exact:true}).click();
  await page.getByLabel('Board profile').selectOption('esp32s3');
  await page.getByRole('button',{name:'Build commissioning image'}).click();
  await expect(page.getByRole('alert').filter({hasText:'The firmware builder is offline'})).toBeVisible();
});
