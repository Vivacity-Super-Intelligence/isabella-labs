import {test,expect} from '@playwright/test';
import {readFile} from 'node:fs/promises';

const password=process.env.VIVACITY_QA_ADMIN_PASSWORD;
const origin=process.env.VIVACITY_QA_ADMIN_URL??'http://127.0.0.1:5187';

test.skip(!password,'Start the local admin test runtime and set VIVACITY_QA_ADMIN_PASSWORD.');

test('private dashboard checks usage, saves a forecast and replays measured runs',async({page})=>{
  await page.goto(origin+'/admin');
  await expect(page.getByRole('heading',{name:'Operator console'})).toBeVisible();
  expect((await page.request.get(origin+'/runtime/v1/admin/harness-preview')).status()).toBe(401);
  await page.getByLabel('Dashboard password').fill(password!);
  await page.getByLabel('Dashboard password').press('Enter');
  await expect(page.getByRole('heading',{name:'The Vivacity Harness'})).toBeVisible();
  await expect(page.getByText('PASS · Placement verified')).toBeVisible();
  await expect(page.locator('canvas')).toBeVisible({timeout:25000});
  await page.getByRole('button',{name:'Play recorded run'}).click();
  const recordedFrame=page.getByRole('slider',{name:'Recorded frame'});
  await expect(recordedFrame).not.toHaveValue('0');
  await page.getByRole('button',{name:'Pause recorded run'}).click();
  await page.getByLabel('Gripper setup').selectOption('1');
  await expect(page.getByText('FAIL · Object dropped')).toBeVisible();
  await page.getByRole('button',{name:'Compare both runs'}).click();
  await expect(page.getByText(/Failed · [\d,]+ steps/)).toBeVisible();
  await page.getByRole('button',{name:'Python SDK'}).click();
  await expect(page.getByText('Proposed interface')).toBeVisible();
  await page.getByRole('button',{name:'CLI',exact:true}).click();
  await expect(page.getByText(/vivacity run inspect/)).toBeVisible();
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
  await expect(page.getByRole('heading',{name:'The Vivacity Harness'})).toBeVisible();
  await expect(page.getByText('PASS · Placement verified')).toBeVisible();
  const sizes=await page.evaluate(()=>({content:document.documentElement.scrollWidth,viewport:innerWidth}));
  expect(sizes.content).toBeLessThanOrEqual(sizes.viewport);
  await expect(page.getByRole('heading',{name:'Measured usage'})).toBeVisible();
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
