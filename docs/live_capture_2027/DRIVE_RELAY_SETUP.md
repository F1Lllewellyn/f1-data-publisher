# Drive second copy: Apps Script relay setup (Matt, about 10 minutes)

Every capture is kept twice: as a GitHub artifact (90 days) and as a file in your
own Google Drive. GitHub sends each recording to a small script that runs in your
Google account and saves it into one folder. The script only adds files. It never
overwrites or deletes anything. GitHub checks each saved file's fingerprint
(SHA-256) against the original.

Use a computer for steps 1 to 5, because the script editor is hard to use on a
phone. Step 6 works on a phone.

## 1. Create the script
1. Go to https://script.google.com, signed in to the Google account whose Drive should hold the copies.
2. Click **New project**. At the top left, rename it from "Untitled project" to **F1 Drive relay**.
3. Delete everything in the editor, paste the whole of `Code.gs`, then click the **Save** (disk) icon.

## 2. Run setup once
1. In the toolbar, choose **setup** from the function drop-down, then click **Run**.
2. Google asks for permission:
   - **Authorization required**: click **Review permissions** and pick your account.
   - **Google hasn't verified this app**: this is normal for your own script. Click **Advanced**, then **Go to F1 Drive relay (unsafe)**.
   - **F1 Drive relay wants to access your Google Account** ("See, edit, create and delete all of your Google Drive files"): click **Allow**. The script only ever creates files and one folder.
3. The **Execution log** opens at the bottom. It shows two lines:
   - `Folder: https://drive.google.com/...`. This is your new **F1 Capture Originals** folder.
   - `GitHub secret GDRIVE_RELAY_SECRET = ...`. Copy that long value. You need it in step 4.

## 3. Deploy it as a web app
1. Click **Deploy**, then **New deployment**.
2. Click the gear next to "Select type" and choose **Web app**.
3. Set **Execute as** to **Me** and **Who has access** to **Anyone**.
   GitHub can't sign in to Google, so the relay has to accept calls from anywhere. It rejects any call without the secret, and the URL itself stays secret too.
4. Click **Deploy**. Then copy the **Web app URL**, which ends in `/exec`.

## 4. Add the two GitHub secrets
In GitHub, open repo **F1Lllewellyn/f1-data-publisher**, then **Settings**, then **Secrets and variables**, then **Actions**, then **New repository secret**. Add two secrets:
- Name `GDRIVE_RELAY_URL`, value: the Web app URL from step 3.
- Name `GDRIVE_RELAY_SECRET`, value: the secret from step 2.

## 5. Tell Claude
Claude then runs a synthetic drill (no F1 data) and confirms that the files appear in **F1 Capture Originals** with matching fingerprints.

## Good to know
- Don't share the URL or the secret. To replace the secret, delete `RELAY_SECRET` under **Project Settings**, then **Script Properties**, run **setup** again and update the GitHub secret.
- If the script code ever changes, go to **Deploy**, then **Manage deployments**, then the pencil icon, and set **Version** to **New version**. Without that, the URL keeps running the old code.
- Each recording arrives as `...zip.part000`, `.part001`, and so on (10 MB each), plus a `...drive-manifest.json`. To rebuild a recording, join the parts in order. The manifest gives the command and the expected SHA-256.
