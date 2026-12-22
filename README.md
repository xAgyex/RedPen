# RedPen for the web, free version

Photograph finished math worksheets and get them back graded in red. No answer key needed. It uses free plans from Google, GitHub and Streamlit, with no credit card.

## Put it online (about 10 minutes)

1. Go to https://aistudio.google.com, sign in with a Google account and create an API key. Don't turn on billing.
2. On https://github.com, create a new **private** repository. Choose **uploading an existing file** and drag in everything from this folder. The files must sit at the top level, not inside a folder.
3. Go to https://share.streamlit.io, sign in with GitHub and create an app from that repository. Set the main file to `app.py`.
4. Open **Advanced settings** and paste this into **Secrets**, using your own values:

   ```toml
   GEMINI_API_KEY = "your key"
   ACCESS_CODE = "a long phrase only your teachers know"
   ```

5. Deploy. Then open the app's sharing settings and choose who can view it.

Never put the API key in a file on GitHub. If no secrets are set, each teacher enters their own free key, and gets their own daily allowance.

## Student privacy

On Google's free plan, Google may use what you send to improve its products, people may review it, and its terms say not to send personal information. So the app covers the top of each page before sending it, shows you exactly what Google will see, and asks you to confirm that no names are showing. Check your school's student data rules too.

The app is for teachers. Google's terms don't allow it to be used by people under 18, and the free plan can't be used for apps offered in the EU, UK or Switzerland.

## Daily limits

Google sets the free limits, shows them in AI Studio, and can change them. In late 2026, users reported about 20 pages a day on the best model and 500 on the lighter one. **Auto** uses the best model first, then the lighter one. Limits reset at midnight Pacific time.

## Using it

- On a phone, tap Upload and choose Take Photo. Use good light and keep the whole page in view on a darker surface.
- Change any mark in the table. The grade, picture and PDF follow.
- Download before you leave. Nothing is saved, so refreshing the page clears it.
- Handwriting recognition makes mistakes. Look over the marks before recording grades.

## Run it on a computer

```
pip install -r requirements.txt
streamlit run app.py
```

## Easy changes

| What | Where |
|---|---|
| Letter grade cut-offs | `score` in `grading.py` |
| Grading rules sent to Gemini, and the models used | `reader.py` |
| Pen colour and sizes | `imaging.py` |
