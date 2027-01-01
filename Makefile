SHELL := /bin/bash
.DEFAULT_GOAL := app

.PHONY: app archive fex-app fex-archive bootstrap ci fetch fetch-mono fetch-runtime fontlink-probe launcher \
	fetch-seven-zip fetch-stdole fetch-swcli-runtime fetch-wine-source icon package \
	printwindow-probe retina-popup-probe screen-readback-probe swcli-helper test theme-probe treeview-probe virtual-filter-probe verify winemac

launcher:
	./macos/Bootstrap/build_bootstrap.sh

bootstrap: launcher

test:
	./scripts/test_bootstrap.sh

fetch:
	./scripts/fetch_dependencies.sh all

fetch-runtime:
	./scripts/fetch_dependencies.sh runtime

fetch-wine-source:
	./scripts/fetch_dependencies.sh wine-source

fetch-mono:
	./scripts/fetch_dependencies.sh mono

fetch-stdole:
	./scripts/fetch_dependencies.sh stdole

fetch-seven-zip:
	./scripts/fetch_dependencies.sh seven-zip

fetch-swcli-runtime:
	./scripts/fetch_dependencies.sh swcli-runtime

swcli-helper:
	./scripts/build_swcli_path_helper.sh

# Optional developer diagnostic; not shipped or launched by the App.
theme-probe:
	bash ./scripts/build_wine_theme_probe.sh

virtual-filter-probe:
	mkdir -p build/native
	"$${MINGW_CXX:-x86_64-w64-mingw32-g++}" -Os -Wall -Wextra -Werror -static \
		native/wine_virtual_filter_probe.cpp -o build/native/wine_virtual_filter_probe.exe -lole32 -lshell32 -luuid

treeview-probe:
	bash ./scripts/build_wine_treeview_probe.sh

printwindow-probe:
	bash ./scripts/build_wine_printwindow_probe.sh

fontlink-probe:
	bash ./scripts/build_wine_fontlink_probe.sh

retina-popup-probe:
	mkdir -p build/native
	"$${MINGW_CC:-x86_64-w64-mingw32-gcc}" -Os -Wall -Wextra -Werror native/wine_retina_popup_probe.c \
		-o build/native/wine_retina_popup_probe.exe -lgdi32 -luser32

screen-readback-probe:
	bash ./scripts/build_wine_screen_readback_probe.sh

icon:
	mkdir -p build/resources
	./scripts/generate_app_icon.swift build/resources

winemac: fetch-wine-source
	./scripts/build_winemac.sh

package: launcher swcli-helper winemac icon fetch-runtime fetch-mono fetch-stdole fetch-seven-zip fetch-swcli-runtime
	./scripts/package_app.sh

verify:
	./scripts/verify_app.sh

app: package
	./scripts/verify_app.sh

archive: app
	mkdir -p build/archive
	source scripts/lib/config.sh; \
		rm -f -- "build/archive/MacSW-$${APP_VERSION}-macOS.zip"; \
		ditto -c -k --sequesterRsrc --keepParent "build/app/MacSW.app" \
		"build/archive/MacSW-$${APP_VERSION}-macOS.zip"

fex-app:
	MACSW_WINE_VARIANT=fex MACSW_APP_OUTPUT="$(CURDIR)/build/app/fex/MacSW.app" $(MAKE) app

fex-archive: fex-app
	mkdir -p build/archive
	source scripts/lib/config.sh; \
		rm -f -- "build/archive/MacSW-$${APP_VERSION}-macOS-fex.zip"; \
		ditto -c -k --sequesterRsrc --keepParent "build/app/fex/MacSW.app" \
		"build/archive/MacSW-$${APP_VERSION}-macOS-fex.zip"

ci: test archive
