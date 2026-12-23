/* global include */
// ***************************************************************************
// *                          Palette                                        *
// ***************************************************************************

// check if OpenHarmony is defined and if not, load it.
if (typeof $ === 'undefined') {
    var OPENHARMONY_PATH = System.getenv('LIB_OPENHARMONY_PATH');
    include((OPENHARMONY_PATH + '/openHarmony.js').replace(/\\/g, "/"));
}

/**
 * @namespace
 * @classdesc Palette dependency helpers.
 */
var Palette = {};

/**
 * Collect palette and drawing color dependencies from the scene.
 * @function
 * @return {object} Compact palette dependency facts.
 */
Palette.getDependencies = function() {
    function paletteStorageName(native) {
        var Loc = PaletteObjectManager.Constants.Location;
        if (native.location === Loc.ENVIRONMENT) return 'environment';
        if (native.location === Loc.JOB) return 'job';
        if (native.location === Loc.SCENE) return 'scene';
        if (native.location === Loc.ELEMENT) return 'element';
        if (native.location === Loc.EXTERNAL) return 'external';
        return 'unknown';
    }

    function serializePalette(palette) {
        var native = palette.paletteObject;
        var loaded = typeof native.isLoaded === 'function'
            ? native.isLoaded()
            : true;
        var colors = [];
        if (loaded) {
            var paletteColors = palette.colors;
            for (var i = 0; i < paletteColors.length; i++) {
                var oColor = paletteColors[i];
                var colorObject = oColor.colorObject;
                var texture = colorObject.isTexture === true;
                var unreadable = false;
                if (texture) {
                    var bitmap = colorObject.bitmap;
                    unreadable = !(
                        Number(colorObject.width) > 0 &&
                        Number(colorObject.height) > 0 &&
                        bitmap &&
                        typeof bitmap.isNull === 'function' &&
                        !bitmap.isNull()
                    );
                }
                colors.push({
                    uid: String(oColor.id),
                    name: String(oColor.name),
                    texture: texture,
                    textureUnreadable: unreadable
                });
            }
        }
        return {
            id: String(palette.id),
            name: String(palette.name),
            path: String(palette.path.path),
            storage: paletteStorageName(native),
            loaded: loaded,
            colors: colors
        };
    }

    function compactPalette(serialized) {
        var uidCounts = {};
        for (var i = 0; i < serialized.colors.length; i++) {
            var uid = serialized.colors[i].uid;
            if (uid) {
                uidCounts[uid] = (uidCounts[uid] || 0) + 1;
            }
        }
        var duplicateUids = [];
        for (var key in uidCounts) {
            if (uidCounts[key] > 1) {
                duplicateUids.push(key);
            }
        }
        var unreadable = [];
        for (var j = 0; j < serialized.colors.length; j++) {
            var color = serialized.colors[j];
            if (color.textureUnreadable) {
                unreadable.push({uid: color.uid, name: color.name});
            }
        }
        return {
            id: serialized.id,
            name: serialized.name,
            path: serialized.path,
            storage: serialized.storage,
            loaded: serialized.loaded,
            duplicateUids: duplicateUids,
            unreadableTextures: unreadable
        };
    }

    function matchesByUid(palettes) {
        var matches = {};
        for (var p = 0; p < palettes.length; p++) {
            var colors = palettes[p].colors;
            for (var c = 0; c < colors.length; c++) {
                var uid = colors[c].uid;
                if (!uid) {
                    continue;
                }
                if (!matches[uid]) {
                    matches[uid] = [];
                }
                matches[uid].push({
                    texture: colors[c].texture,
                    readable: !colors[c].textureUnreadable,
                    name: colors[c].name,
                    path: palettes[p].path
                });
            }
        }
        return matches;
    }

    function findUsableTexture(candidates) {
        for (var i = 0; i < candidates.length; i++) {
            if (candidates[i].texture && candidates[i].readable) {
                return candidates[i];
            }
        }
        return null;
    }

    function findTexture(candidates) {
        for (var i = 0; i < candidates.length; i++) {
            if (candidates[i].texture) {
                return candidates[i];
            }
        }
        return null;
    }

    function colorOverridePaths(nodePath) {
        var override = node.getColorOverride(nodePath);
        var entry = {
            node: String(nodePath),
            palettePaths: [],
            texturePaths: []
        };
        if (!override) {
            return entry;
        }
        var pairs = [
            ['getNumPalettes', 'palettePath'],
            ['getNumColorOverrides', 'getOverridePalettePath'],
            ['getNumSelectedColors', 'getSelectedPalettePath']
        ];
        for (var s = 0; s < pairs.length; s++) {
            var countFunction = override[pairs[s][0]];
            var pathFunction = override[pairs[s][1]];
            if (typeof countFunction !== 'function' ||
                typeof pathFunction !== 'function') {
                continue;
            }
            var count = Number(countFunction());
            for (var i = 0; i < count; i++) {
                var rawPath = String(pathFunction(i) || '');
                if (rawPath) {
                    entry.palettePaths.push(rawPath);
                }
            }
        }
        if (typeof override.getNumColorOverrides === 'function' &&
            typeof override.getOverrideTexturePath === 'function') {
            var textureCount = Number(override.getNumColorOverrides());
            for (var t = 0; t < textureCount; t++) {
                var texturePath = String(
                    override.getOverrideTexturePath(t) || ''
                );
                if (texturePath) {
                    entry.texturePaths.push(texturePath);
                }
            }
        }
        return entry;
    }

    var readNodes = {};
    var layers = {};
    var overrides = [];

    function walk(groupPath) {
        var subNodes = node.subNodes(groupPath);
        for (var i = 0; subNodes && i < subNodes.length; i++) {
            var nodePath = String(subNodes[i]);
            var nodeType = String(node.type(nodePath)).toUpperCase();
            if (nodeType === 'GROUP') {
                walk(nodePath);
            } else if (nodeType === 'READ') {
                var elementId = Number(node.getElementId(nodePath));
                if (elementId < 0) {
                    continue;
                }
                if (!readNodes[elementId]) {
                    readNodes[elementId] = [];
                }
                readNodes[elementId].push(nodePath);
                if (!layers[elementId]) {
                    layers[elementId] = {};
                }
                var layer = String(
                    node.getTextAttr(
                        nodePath, 1, 'DRAWING.ELEMENT.LAYER'
                    ) || ''
                );
                layers[elementId][layer] = true;
            } else if (
                nodeType === 'COLOR_OVERRIDE_TVG' ||
                nodeType === 'COLOR_OVERRIDE' ||
                nodeType === 'COLOUR_OVERRIDE'
            ) {
                overrides.push(colorOverridePaths(nodePath));
            }
        }
    }

    walk(node.root());

    var sceneSerialized = [];
    var scenePaletteObjects = $.scene.palettes;
    for (var sp = 0; sp < scenePaletteObjects.length; sp++) {
        sceneSerialized.push(serializePalette(scenePaletteObjects[sp]));
    }
    var sceneMatches = matchesByUid(sceneSerialized);

    var paletteFacts = [];
    var seenPaletteKeys = {};
    var uidNames = {};

    function addPalette(serialized, isScene) {
        var key = serialized.id + '|' + serialized.path;
        if (!seenPaletteKeys[key]) {
            seenPaletteKeys[key] = true;
            paletteFacts.push(compactPalette(serialized));
        }
        if (isScene) {
            for (var i = 0; i < serialized.colors.length; i++) {
                if (serialized.colors[i].uid) {
                    uidNames[serialized.colors[i].uid] =
                        serialized.colors[i].name;
                }
            }
        }
    }

    for (var si = 0; si < sceneSerialized.length; si++) {
        addPalette(sceneSerialized[si], true);
    }

    var elementIds = {};
    var elementCount = Number(element.numberOf());
    for (var e = 0; e < elementCount; e++) {
        elementIds[Number(element.id(e))] = true;
    }
    for (var readId in readNodes) {
        elementIds[readId] = true;
    }

    var drawingChecks = 0;
    var drawingTotal = 0;
    var colorUsages = 0;
    var drawingIssues = [];

    for (var key in elementIds) {
        var currentId = Number(key);
        var oElement = new $.oElement(currentId);
        var elementSerialized = [];
        var paletteObjects = oElement.palettes;
        for (var p = 0; p < paletteObjects.length; p++) {
            var serialized = serializePalette(paletteObjects[p]);
            elementSerialized.push(serialized);
            addPalette(serialized, false);
            for (var ci = 0; ci < serialized.colors.length; ci++) {
                var elementUid = serialized.colors[ci].uid;
                if (elementUid && !uidNames[elementUid]) {
                    uidNames[elementUid] = serialized.colors[ci].name;
                }
            }
        }

        var elementMatches = matchesByUid(elementSerialized);
        var readNodesForElement = readNodes[key] || [];
        var readNode = readNodesForElement.length
            ? readNodesForElement[0]
            : ('element ' + currentId);
        var elementLayers = layers[key] || {'': true};
        var drawingCount = Number(Drawing.numberOf(currentId));
        drawingTotal += drawingCount;
        for (var layerName in elementLayers) {
            for (var d = 0; d < drawingCount; d++) {
                drawingChecks++;
                var drawingName = String(Drawing.name(currentId, d));
                var keyData = {
                    elementId: currentId,
                    exposure: drawingName
                };
                if (layerName) {
                    keyData.layer = layerName;
                }
                var drawingKey = Drawing.Key(keyData);
                var usedColors = (
                    DrawingTools.getDrawingUsedColorsWithSource(drawingKey)
                );
                for (var u = 0; usedColors && u < usedColors.length; u++) {
                    var source = String(usedColors[u].colorSource);
                    var colorId = String(usedColors[u].colorId || '')
                        .replace(/^0x/i, '')
                        .toLowerCase();
                    if (source === 'PENCIL_TEXTURE' &&
                        /^0+$/.test(colorId)) {
                        continue;
                    }
                    colorUsages++;
                    var context = {
                        elementId: currentId,
                        readNode: readNode,
                        drawing: drawingName,
                        layer: layerName,
                        uid: colorId,
                        source: source
                    };
                    if (!colorId) {
                        context.code = 'DRAWING_COLORS.INVALID';
                        context.message = 'Drawing color UID is invalid.';
                        drawingIssues.push(context);
                        continue;
                    }
                    var candidates = (elementMatches[colorId] || [])
                        .concat(sceneMatches[colorId] || []);
                    if (!candidates.length) {
                        context.code = 'DRAWING_COLORS.MISSING';
                        context.message =
                            'Color UID is absent from the element and ' +
                            'scene palettes.';
                        context.color = uidNames[colorId] || '';
                        drawingIssues.push(context);
                        continue;
                    }
                    if (source !== 'PENCIL_TEXTURE') {
                        continue;
                    }
                    if (findUsableTexture(candidates)) {
                        continue;
                    }
                    var texture = findTexture(candidates);
                    if (!texture) {
                        context.code = 'PENCIL_TEXTURES.MISSING';
                        context.message =
                            'No texture pot for this UID; only solid ' +
                            'colors are loaded in the context.';
                        context.color = uidNames[colorId] || '';
                    } else {
                        context.code = 'PENCIL_TEXTURES.UNREADABLE';
                        context.message =
                            'Texture pot exists but has no readable image.';
                        context.color = texture.name;
                        context.path = texture.path;
                    }
                    drawingIssues.push(context);
                }
            }
        }
    }

    return {
        project: String(scene.currentProjectPath()),
        palettes: paletteFacts,
        drawingIssues: drawingIssues,
        overrides: overrides,
        drawingChecks: drawingChecks,
        stats: {
            elements: elementCount,
            drawings: drawingTotal,
            colorUsages: colorUsages,
            palettes: paletteFacts.length
        }
    };
};
