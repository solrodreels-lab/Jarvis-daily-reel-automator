name: Daily Reel

on:
  schedule:
    # 8 AM Mountain: 15:00 UTC (MST, winter) and 14:00 UTC (MDT, summer).
    # The gate job lets only the run that lands on 8 AM America/Denver proceed.
    - cron: "0 14 * * *"
    - cron: "0 15 * * *"
  workflow_dispatch:

permissions:
  contents: write

concurrency:
  group: daily-reel
  cancel-in-progress: false

jobs:
  gate:
    runs-on: ubuntu-latest
    outputs:
      run: ${{ steps.check.outputs.run }}
    steps:
      - name: Check it is 8 AM Mountain time
        id: check
        run: |
          hour=$(TZ=America/Denver date +%H)
          echo "Denver hour: $hour (event: ${{ github.event_name }})"
          if [ "${{ github.event_name }}" = "schedule" ] && [ "$hour" != "08" ]; then
            echo "run=false" >> "$GITHUB_OUTPUT"
          else
            echo "run=true" >> "$GITHUB_OUTPUT"
          fi

  build-and-upload:
    needs: gate
    if: needs.gate.outputs.run == 'true'
    runs-on: ubuntu-latest
    timeout-minutes: 35

    steps:
      - name: Checkout
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install system packages
        run: |
          sudo apt-get update
          sudo apt-get install -y ffmpeg espeak-ng

      - name: Install Piper TTS
        run: |
          mkdir -p $HOME/.local/share
          curl -L https://github.com/rhasspy/piper/releases/download/v1.2.0/piper_amd64.tar.gz | tar xz -C $HOME/.local/share
          echo "$HOME/.local/share/piper" >> $GITHUB_PATH
          echo "LD_LIBRARY_PATH=$HOME/.local/share/piper" >> $GITHUB_ENV
          $HOME/.local/share/piper/piper --version

      - name: Install Python dependencies
        run: pip install -r requirements.txt

      - name: Run the reel generator
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          GROQ_API_KEY: ${{ secrets.GROQ_API_KEY }}
          POLLINATIONS_API_KEY: ${{ secrets.SHOCKED }}
          PIXABAY_API_KEY: ${{ secrets.PIXABAY_API_KEY }}
          YT_CLIENT_ID: ${{ secrets.YT_CLIENT_ID }}
          YT_CLIENT_SECRET: ${{ secrets.YT_CLIENT_SECRET }}
          YT_REFRESH_TOKEN: ${{ secrets.YT_REFRESH_TOKEN }}
          YT_PRIVACY: public
        run: python main.py

      - name: Save topic history
        if: always()
        run: |
          if [ -f used_topics.txt ] && [ -n "$(git status --porcelain used_topics.txt)" ]; then
            git config user.name "github-actions[bot]"
            git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
            git add used_topics.txt
            git commit -m "Update topic history"
            git push
          fi

      - name: Upload videos as artifacts
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: daily-reels
          path: output/*.mp4
          if-no-files-found: ignore
