import {test,expect} from "@playwright/test";
import {readFileSync} from "node:fs";
const snapshot=JSON.parse(readFileSync(new URL("../../src/grading/initial-health.json",import.meta.url),"utf8"));

test("mobile alert opens grading health independently of the model feed",async({page})=>{
  await page.route("**/api/**",route=>route.fulfill({status:503,contentType:"application/json",body:'{"error":"test offline"}'}));
  await page.route("https://raw.githubusercontent.com/deshawnclark116-prog/mlb-picks2/state/grading-health-shadow/**",route=>
    route.fulfill({status:200,contentType:"application/json",headers:{"access-control-allow-origin":"*"},body:JSON.stringify({...snapshot,published_at_utc:new Date().toISOString()})}));
  await page.goto("/");
  await page.locator("#grading-health-alert-btn").click();
  const panel=page.locator("#grading-health");
  await expect(panel.getByRole("heading",{name:"Grading health"})).toBeVisible();
  await expect(panel.getByText("Published audit snapshot loaded.",{exact:false})).toBeVisible();
  await expect(panel.getByText("Automatic grading alert delivery is not connected.",{exact:false})).toBeVisible();
  await expect(panel.getByRole("heading",{name:"NFL",exact:true})).toBeVisible();
  await expect(panel.getByText("632",{exact:true})).toBeVisible();
  await panel.getByRole("heading",{name:"Tennis",exact:true}).scrollIntoViewIfNeeded();
  await expect(panel.getByRole("heading",{name:"Tennis",exact:true})).toBeVisible();
  await page.screenshot({path:"test-results/grading-health-mobile.png"});
});
