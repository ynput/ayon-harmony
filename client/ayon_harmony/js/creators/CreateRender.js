/* global AyonHarmony:writable, include */
// ***************************************************************************
// *                             CreateRender                                *
// ***************************************************************************


// check if AyonHarmony is defined and if not, load it.
if (typeof AyonHarmony === 'undefined') {
    var AYON_HARMONY_JS = System.getenv('AYON_HARMONY_JS') + '/AyonHarmony.js';
    include(AYON_HARMONY_JS.replace(/\\/g, "/"));
}


/**
 * @namespace
 * @classdesc Code creating render containers in Harmony.
 */
var CreateRender = function() {};


/**
 * Create render instance.
 * @function
 * @param {array} args Arguments for instance.
 */
CreateRender.prototype.create = function(args) {
    var nodeName = args[0];
    var nodePath = args[1];

    node.setTextAttr(nodeName, 'DRAWING_TYPE', 1, 'PNG4');
    node.setTextAttr(nodeName, 'DRAWING_NAME', 1, nodePath);
    node.setTextAttr(nodeName, 'MOVIE_PATH', 1, nodePath);
};

// add self to AYON Loaders
AyonHarmony.Creators.CreateRender = new CreateRender();
