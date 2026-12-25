#!/bin/zsh
# Builds dist/Lesson Video Maker.app and its DMG. Needs, on this Mac only: uv, TeX Live and Xcode's tools.
# Every build after the first gets the next version: 0.1.0, 0.1.1, 0.1.2...
set -e
cd "${0:A:h}"
export PATH="/Library/TeX/texbin:$HOME/.local/bin:$PATH" PYTHONDONTWRITEBYTECODE=1
name="Lesson Video Maker"
python=build/python/bin/python3.12
packages=build/python/lib/python3.12/site-packages

# The slow parts are kept in build/. Delete one to make it again.
if [[ ! -x $python ]]; then
  mkdir -p build
  source=$(readlink -f "$(uv python find --managed-python 3.12)")
  cp -Rc "${source:h:h}" build/python
  rm -f build/python/lib/python3.12/EXTERNALLY-MANAGED
  uv pip install --python $python -r requirements.txt
fi
if [[ ! -d build/tex ]]; then
  $python build_tex.py build/tex $packages/manimlib/tex_templates.yml
fi
if [[ ! -d build/model ]]; then
  $python build_model.py build/model
fi

version=$(<VERSION)
while [[ -e "dist/$name $version.dmg" ]]; do version="${version%.*}.$(( ${version##*.} + 1 ))"; done
echo $version > VERSION

app="dist/$name.app/Contents"
rm -rf "dist/$name.app"
mkdir -p "$app/MacOS" "$app/Resources/app" "$app/Resources/bin"
sed "s/VERSION/$version/" assets/Info.plist > "$app/Info.plist"
clang -O2 -arch arm64 -mmacosx-version-min=15.0 launcher.c -o "$app/MacOS/$name"
/usr/libexec/PlistBuddy -c "Set :CFBundleExecutable $name" "$app/Info.plist"
cp -R assets/icon.icns assets/NOTICE.txt assets/licences "$app/Resources/"
cp -R app.py updates.py models.py scene_template.py voice.py VERSION ui voices "$app/Resources/app/"
cp -Rc build/python build/tex build/model "$app/Resources/"
cp $packages/imageio_ffmpeg/binaries/ffmpeg-* "$app/Resources/bin/ffmpeg"

# Leave out what no lesson, voice or window ever loads.
p="$app/Resources/python"; s="$p/lib/python3.12/site-packages"
rm -rf $s/{gradio,gradio_client,llvmlite,numba,pandas,sklearn,librosa,jedi,pip,hf_xet,tensorboardX,webdataset,imageio_ffmpeg,fastapi,uvicorn,starlette,narwhals,pytz} \
  $s/torch/{include,share} $p/{include,share} $p/lib/{tcl*,tk*,libtcl*,itcl*,thread*,pkgconfig}(N) \
  $p/lib/python3.12/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3,config-3.12-darwin}
find $s/torch/bin -type f ! -name torch_shm_manager -delete
find $p/bin -mindepth 1 ! -name python3.12 -delete
t="$app/Resources/tex"
rm -rf $t/bin/universal-darwin/{lua*,dvilua*} $t/texmf-dist/fonts/{afm,opentype,source}
find $t $p -type l ! -exec test -e {} \; -delete  # links to what was just removed
for tool in dvisvgm pdftex kpsewhich; do
  lipo $t/bin/universal-darwin/$tool -thin arm64 -output build/thin && mv build/thin $t/bin/universal-darwin/$tool
done
mktexlsr $t/texmf-dist >/dev/null 2>&1

find "$app/Resources" -name __pycache__ -type d -prune -exec rm -rf {} +
# uv writes this Mac's home folder into Python's build settings and library name.
sed -i '' "s|$HOME|/Users/builder|g" "$p/lib/python3.12/_sysconfigdata__darwin_darwin.py"
install_name_tool -id @rpath/libpython3.12.dylib "$p/lib/libpython3.12.dylib" 2>/dev/null
codesign --force -s - "$p/lib/libpython3.12.dylib"
if grep -rqa "$HOME" "dist/$name.app"; then echo "This Mac's home folder is still in the app." >&2; exit 1; fi
chmod -R u+w,go+rX "dist/$name.app"
xattr -cr "dist/$name.app"
# The app can update from the small zip when these folders have the same fingerprint. See updates.py.
runtime=$(cd "$app/Resources" && find python tex model bin -type f -print0 | LC_ALL=C sort -z \
  | xargs -0 shasum -a 256 | shasum -a 256 | cut -c1-12)
echo $runtime > "$app/Resources/app/RUNTIME"
codesign --force -s - "dist/$name.app"
codesign --verify --strict "dist/$name.app"

update="$PWD/dist/Lesson-Video-Maker-$version-update-$runtime.zip"
(cd "dist/$name.app" && zip -qrX "$update" Contents -x "Contents/Resources/"{python,tex,model,bin}"/*")

rm -rf build/dmg && mkdir -p build/dmg
cp -Rc "dist/$name.app" build/dmg/
ln -s /Applications build/dmg/Applications
hdiutil create -quiet -ov -volname "$name" -srcfolder build/dmg -format ULFO build/fast.dmg
# A second, stronger pass keeps the DMG under the 2 GiB that GitHub allows per file.
hdiutil convert -quiet build/fast.dmg -format ULMO -o "dist/$name $version.dmg"
rm -f build/fast.dmg
rm -rf build/dmg
du -sh "$update" "dist/$name.app" "dist/$name $version.dmg"
